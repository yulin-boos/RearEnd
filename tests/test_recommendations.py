import json
import sqlite3
import time

from fastapi.testclient import TestClient
import httpx
import pytest

from Common.errors import DatabaseError
from Common.schemas import Prediction
from Shop.catalog import ProductCatalog
from Shop.recommendations import crop_in, product_match
from Shop.recommendation_schemas import RecommendationCause
from tests.test_api import StubRecognizer
from tests.test_chat import completion, make_app, recognize, settings
from tests.test_guidance import draft, guided_completion, question
from tests.test_users import bearer, register
from Visual.recognition.labels import LabelCatalog


class TomatoRecognizer(StubRecognizer):
    def predict(self, image, top_k):
        catalog = LabelCatalog()
        return [Prediction(**catalog.describe(0, "Tomato___Late_blight").model_dump(), confidence=0.907),
                Prediction(**catalog.describe(1, "Tomato___healthy").model_dump(), confidence=0.093)][:top_k], 1.0


class HealthyRecognizer(StubRecognizer):
    def predict(self, image, top_k):
        return [Prediction(**LabelCatalog().describe(0, "Tomato___healthy").model_dump(), confidence=0.95)], 1.0


def query(client, identifier, headers=None, **params):
    return client.get("/api/v1/products/recommendations", headers=headers or {},
                      params={"recognition_id": identifier, **params})


def ids(response):
    return [item["product"]["id"] for item in response["products"]]


def test_recognition_only_matches_real_crop_specific_products_without_provider_calls(settings):
    def no_provider(request):
        raise AssertionError("Recommendation queries must not call an AI provider")
    with TestClient(make_app(settings, no_provider, recognizer=TomatoRecognizer)) as client:
        identifier = recognize(client, auto_analyze="false").json()["request_id"]
        before = client.app.state.chat.store.get(identifier)
        response = query(client, identifier)
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        data = response.json()
        assert data["status"] == "ready" and data["crop"] == "番茄" and data["crop_source"] == "recognition"
        assert data["revision"] == 0
        assert data["causes"] == [{"name": "晚疫病", "source": "recognition", "confidence": 0.907}]
        assert "hn-8521914" in ids(data)
        assert "hn-8484277" not in ids(data)  # Its structured target metadata does not list late blight.
        for item in data["products"]:
            product = item["product"]
            assert product == client.get("/api/v1/products/" + product["id"]).json()
            assert client.get(product["image"]).status_code == 200
            assert item["reason"] and item["matched_terms"] and item["match_type"] == "cause"
        assert query(client, identifier).json() == data
        assert client.app.state.chat.store.get(identifier) == before


def test_auto_analysis_and_free_chat_update_recommendations_with_latest_crop(settings):
    replies = iter(["当前候选为番茄晚疫病，仍需核实病斑特征。", "用户确认实际为黄瓜，当前考虑白粉病。"])
    with TestClient(make_app(settings, lambda request: httpx.Response(200, json=completion(next(replies))),
                             recognizer=TomatoRecognizer)) as client:
        result = recognize(client).json()
        first = result["chat"]["recommendations"]
        assert result["chat"]["revision"] == 1 and first["revision"] == 1
        assert first["status"] == "ready" and "hn-8521914" in ids(first)
        identifier = result["request_id"]
        reply = client.post("/api/v1/chat", json={"recognition_id": identifier, "message": "纠正一下，实际是黄瓜，叶片有白色粉层。"})
        assert reply.status_code == 200
        data = reply.json()
        assert data["revision"] == 2
        rec = data["recommendations"]
        assert rec["crop"] == "黄瓜" and rec["crop_source"] == "user_report"
        assert [cause["name"] for cause in rec["causes"]] == ["白粉病"]
        assert "hn-8732359" in ids(rec) and "hn-8521914" not in ids(rec)
        assert query(client, identifier, revision=2).json() == rec
        stale = query(client, identifier, revision=1)
        assert stale.status_code == 409 and stale.json()["error"]["code"] == "conversation_changed"
        context = client.app.state.chat.store.get(identifier)["context"]
        assert context["top_prediction"]["crop"] == "番茄" and context["top_prediction"]["confidence"] == 0.907


def test_guidance_recommendations_refresh_without_persisting_product_quotes(settings):
    calls = []
    def handler(request):
        payload = json.loads(request.content)
        calls.append(payload)
        data = draft()
        if len(calls) > 1:
            data["analysis"] = "实际作物为黄瓜，症状可能与白粉病有关。"
            data["questions"] = [question("onset")]
        return httpx.Response(200, json=guided_completion(data))
    with TestClient(make_app(settings, handler, recognizer=TomatoRecognizer)) as client:
        identifier = recognize(client, auto_analyze="false").json()["request_id"]
        first = client.post("/api/v1/chat/guidance", json={"recognition_id": identifier}).json()
        assert first["recommendations"]["status"] == "needs_information"
        second = client.post("/api/v1/chat/guidance", json={"recognition_id": identifier, "revision": 1,
            "answers": {"crop": "黄瓜", "symptoms": "白色粉层"}}).json()
        assert second["recommendations"]["status"] == "ready"
        assert "hn-8732359" in ids(second["recommendations"])
        stored = client.app.state.chat.store.get(identifier)["context"]["guidance"]
        assert "recommendations" not in stored
        rows = json.loads((settings.product_data_dir / "products.json").read_text(encoding="utf-8"))
        target = next(row for row in rows if row["id"] == "hn-8732359")
        target["price"] = target["price_max"] = 123.45
        client.app.state.product_catalog._install(rows)
        saved = client.get("/api/v1/chat/guidance/" + identifier).json()
        product = next(item["product"] for item in saved["recommendations"]["products"] if item["product"]["id"] == target["id"])
        assert product["price"] == 123.45 and saved["revision"] == second["revision"]
        assert len(calls) == 2
    with TestClient(make_app(settings, handler, recognizer=TomatoRecognizer)) as client:
        restored = client.get("/api/v1/chat/guidance/" + identifier).json()
        assert restored["revision"] == 2 and restored["recommendations"]["status"] == "ready"
        assert len(calls) == 2


def test_stale_guidance_does_not_attach_old_recommendations(settings):
    def handler(request):
        if "response_format" in json.loads(request.content):
            data = draft()
            data["analysis"] = "目前考虑番茄晚疫病。"
            return httpx.Response(200, json=guided_completion(data))
        return httpx.Response(200, json=completion("用户已纠正作物，当前考虑黄瓜白粉病。"))
    with TestClient(make_app(settings, handler, recognizer=TomatoRecognizer)) as client:
        identifier = recognize(client, auto_analyze="false").json()["request_id"]
        client.post("/api/v1/chat/guidance", json={"recognition_id": identifier})
        client.post("/api/v1/chat", json={"recognition_id": identifier, "message": "实际是黄瓜，叶片白色粉层。"})
        stale = client.get("/api/v1/chat/guidance/" + identifier).json()
        assert stale["stale"] and stale["recommendations"]["status"] == "stale"
        assert not stale["recommendations"]["products"]
        assert query(client, identifier).json()["crop"] == "黄瓜"


@pytest.mark.parametrize("recognizer,threshold,status", [(TomatoRecognizer, 0.99, "needs_information"),
                                                           (HealthyRecognizer, 0.5, "not_required")])
def test_low_confidence_and_healthy_results_do_not_sell_treatment(settings, recognizer, threshold, status):
    with TestClient(make_app(settings, lambda request: httpx.Response(200, json=completion()), recognizer=recognizer)) as client:
        identifier = recognize(client, auto_analyze="false", confidence=threshold).json()["request_id"]
        result = query(client, identifier).json()
        assert result["status"] == status and result["products"] == []


@pytest.mark.parametrize("analysis", ["不是晚疫病，未见红蜘蛛，也没有缺镁。", "晚疫病已排除，需要进一步观察。",
                                     "暂时不能确认病因，叶片发黄有多种可能。",
                                     "最初考虑晚疫病，但根据补充信息，晚疫病已排除，需要进一步观察。"])
def test_negative_or_uncertain_analysis_overrides_image_candidate(settings, analysis):
    with TestClient(make_app(settings, lambda request: httpx.Response(200, json=completion(analysis)), recognizer=TomatoRecognizer)) as client:
        data = recognize(client).json()["chat"]["recommendations"]
        assert data["status"] == "needs_information" and data["products"] == [] and data["causes"] == []


def test_nutrient_deficiency_uses_fertilizer_and_no_unrelated_pesticides(settings):
    with TestClient(make_app(settings, lambda request: httpx.Response(200, json=completion("不像晚疫病，当前考虑缺镁，需要核实营养状况。")), recognizer=TomatoRecognizer)) as client:
        result = recognize(client).json()["chat"]["recommendations"]
        assert result["status"] == "ready" and [cause["name"] for cause in result["causes"]] == ["缺镁"]
        assert all(item["product"]["category"] == "fertilizer" for item in result["products"])


def test_no_matching_disease_returns_empty_instead_of_unrelated_products(settings):
    with TestClient(make_app(settings, lambda request: httpx.Response(200, json=completion("当前考虑黄龙病，需要进一步复核。")), recognizer=TomatoRecognizer)) as client:
        result = recognize(client).json()["chat"]["recommendations"]
        assert result["status"] == "no_matches" and result["products"] == []


def test_private_conversation_access_is_checked_before_catalog(settings, monkeypatch):
    with TestClient(make_app(settings, lambda request: httpx.Response(200, json=completion()), recognizer=TomatoRecognizer)) as client:
        owner, other = register(client).json(), register(client, "other_user").json()
        client.app.state.users.bootstrap_admin("other_user")
        identifier = client.app.state.chat.create_general(owner["user"]["id"])
        monkeypatch.setattr(client.app.state.product_catalog, "ensure_loaded", lambda: (_ for _ in ()).throw(DatabaseError()))
        for headers in [{}, bearer(other)]:
            assert query(client, identifier, headers=headers).status_code == 404
        assert query(client, identifier, headers={"Authorization": "Bearer invalid"}).status_code == 401
        assert query(client, identifier, headers=bearer(owner)).status_code == 503


def test_catalog_outage_does_not_undo_successful_chat(settings, monkeypatch):
    with TestClient(make_app(settings, lambda request: httpx.Response(200, json=completion("当前候选是番茄晚疫病。")), recognizer=TomatoRecognizer)) as client:
        identifier = recognize(client, auto_analyze="false").json()["request_id"]
        monkeypatch.setattr(client.app.state.product_catalog, "snapshot", lambda: (_ for _ in ()).throw(DatabaseError()))
        response = client.post("/api/v1/chat", json={"recognition_id": identifier, "message": "番茄晚疫病该如何观察？"})
        assert response.status_code == 200
        result = response.json()
        assert result["recommendations"]["status"] == "unavailable" and result["revision"] == 1
        assert result["recommendations"]["error_code"] == "database_unavailable"
        assert client.app.state.chat.store.get(identifier)["history"][-1]["content"] == result["reply"]
        assert query(client, identifier).status_code == 503


def test_limits_revision_expiry_and_forged_causes(settings):
    with TestClient(make_app(settings, lambda request: httpx.Response(200, json=completion()), recognizer=TomatoRecognizer)) as client:
        identifier = recognize(client, auto_analyze="false").json()["request_id"]
        assert len(query(client, identifier, limit=1).json()["products"]) == 1
        assert len(ids(query(client, identifier, limit=10).json())) == len(set(ids(query(client, identifier, limit=10).json())))
        for params in [{"limit": 0}, {"limit": 11}, {"revision": -1}]:
            assert query(client, identifier, **params).status_code == 422
        assert query(client, "bad-id").status_code == 422
        assert query(client, "f" * 32).status_code == 404
        assert query(client, identifier, cause="白粉病", crop="苹果").json()["crop"] == "番茄"
        with sqlite3.connect(settings.chat_db_path) as connection:
            connection.execute("UPDATE conversations SET expires_at=?", (time.time() - 1,))
        assert query(client, identifier).status_code == 404


@pytest.mark.parametrize("text,crop", [("樱桃", "樱桃"), ("桃", "桃"), ("不是番茄，是苹果", "苹果"), ("番茄还是黄瓜", None)])
def test_crop_corrections_and_overlapping_names(text, crop):
    assert crop_in(text) == crop


@pytest.mark.parametrize("report", ["这不是番茄，具体作物还不清楚。", "番茄已排除，具体作物还不清楚。"])
def test_rejected_crop_does_not_fall_back_to_the_image_candidate(settings, report):
    with TestClient(make_app(settings, lambda request: httpx.Response(200, json=completion("仍需核实晚疫病候选。")),
                             recognizer=TomatoRecognizer)) as client:
        identifier = recognize(client, auto_analyze="false").json()["request_id"]
        response = client.post("/api/v1/chat", json={"recognition_id": identifier, "message": report})
        data = response.json()["recommendations"]
        assert data["crop"] is None and data["crop_source"] == "user_report"
        assert data["status"] == "needs_information" and data["products"] == []


def test_healthy_image_candidate_does_not_describe_a_corrected_crop(settings):
    with TestClient(make_app(settings, lambda request: httpx.Response(200, json=completion("需要重新核实健康状态。")),
                             recognizer=HealthyRecognizer)) as client:
        identifier = recognize(client, auto_analyze="false").json()["request_id"]
        response = client.post("/api/v1/chat", json={"recognition_id": identifier, "message": "实际是苹果，并不是番茄。"})
        data = response.json()["recommendations"]
        assert data["crop"] == "苹果" and data["status"] == "needs_information"
        assert data["products"] == []


def test_structured_crop_and_component_restrictions_prevent_substring_matches(settings):
    catalog = ProductCatalog(settings.product_data_dir)
    pesticide = catalog.get("hn-8236015").model_copy(update={"attributes": {
        "农药登记证号": "PD20171016", "适用作物": "樱桃", "防治对象": "红蜘蛛"}})
    causes = [RecommendationCause(name="红蜘蛛", source="analysis")]
    assert product_match(pesticide, "桃", causes, "") is None
    assert product_match(pesticide, "樱桃", causes, "") is not None
    fertilizer = catalog.get("hn-8481798").model_copy(update={"attributes": {"主要成分": "含钙，不含镁"}})
    assert product_match(fertilizer, "番茄", [RecommendationCause(name="缺镁", source="analysis")], "") is None


def test_pesticide_titles_without_registration_do_not_become_physical_controls(settings):
    product = ProductCatalog(settings.product_data_dir).get("hn-8236015").model_copy(update={"attributes": {}})
    assert product_match(product, "苹果", [RecommendationCause(name="红蜘蛛", source="analysis")], "") is None
