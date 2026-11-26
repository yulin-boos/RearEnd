"""Match current, guarded plant analysis to real catalog records, without generating products."""
import re

from Shop.recommendation_schemas import ProductRecommendations, RecommendationCause, RecommendedProduct

# Vocabulary describes searchable observations, not pesticide/diagnosis treatment rules.
CROP_NAMES = {
    "番茄": ("番茄", "西红柿"), "马铃薯": ("马铃薯", "土豆"), "苹果": ("苹果",),
    "葡萄": ("葡萄",), "黄瓜": ("黄瓜",), "草莓": ("草莓",), "甜椒": ("甜椒", "青椒"),
    "辣椒": ("辣椒",), "玉米": ("玉米",), "小麦": ("小麦",), "水稻": ("水稻",),
    "桃": ("桃树", "桃子", "桃"), "柑橘": ("柑橘", "橘子", "橙子"), "樱桃": ("樱桃",),
    "蓝莓": ("蓝莓",), "覆盆子": ("覆盆子",), "大豆": ("大豆",), "南瓜": ("南瓜",),
    "月季": ("月季",), "玫瑰": ("玫瑰",), "香蕉": ("香蕉",), "花生": ("花生",),
}
CROP_GROUPS = {
    "蔬菜": {"番茄", "马铃薯", "黄瓜", "甜椒", "辣椒", "南瓜"},
    "果树": {"苹果", "葡萄", "桃", "柑橘", "樱桃", "蓝莓", "覆盆子", "香蕉"},
    "水果": {"苹果", "葡萄", "桃", "柑橘", "樱桃", "蓝莓", "覆盆子", "香蕉", "草莓"},
    "大田作物": {"玉米", "小麦", "水稻", "大豆", "花生"},
    "花卉": {"月季", "玫瑰"},
    "蔬果": {"番茄", "马铃薯", "黄瓜", "甜椒", "辣椒", "南瓜", "苹果", "葡萄", "桃", "柑橘", "樱桃", "蓝莓", "覆盆子", "香蕉", "草莓"},
    "薯芋类": {"马铃薯"},
}
DISEASES = ("晚疫病", "早疫病", "白粉病", "霜霉病", "灰霉病", "黑星病", "黑腐病", "黑痘病",
            "炭疽病", "锈病", "叶斑病", "叶枯病", "叶霉病", "斑枯病", "靶斑病", "褐斑病",
            "细菌性斑点病", "青枯病", "枯萎病", "根腐病", "立枯病", "溃疡病", "疮痂病",
            "花叶病毒病", "黄化曲叶病毒病", "病毒病", "黄龙病", "灰斑病", "大斑病", "叶焦病")
PESTS = ("叶螨", "红蜘蛛", "螨虫", "蚜虫", "粉虱", "蓟马", "介壳虫", "蚧壳虫", "菜青虫", "潜叶蛾")
NUTRIENTS = {"缺氮": "氮", "缺磷": "磷", "缺钾": "钾", "缺钙": "钙", "缺镁": "镁", "缺铁": "铁", "缺锌": "锌", "缺硼": "硼"}
WATER_CAUSES = ("缺水", "水分不足", "干旱", "积水", "浇水过多", "肥害", "施肥过量")
NEGATION = re.compile(r"(?:不是|并非|不像|不支持|未见|没有|排除|无需|不要|不建议|不推荐|避免|不含|不能证明|无法证明|不能确认|无法确认|不能判断|无法判断|不能确定|无法确定)[^，。；！？\n]{0,8}$")
NEGATIVE_SUFFIX = re.compile(r"^.{0,3}(?:已排除|已被排除|不成立|可能性很低|可能性不大|证据不足|不太可能)")
CLAUSE = re.compile(r"[，。；！？\n]")
CROP_ALIASES = {name: crop for crop, names in CROP_NAMES.items() for name in names}
CROP_PATTERN = re.compile("|".join(re.escape(name) for name in sorted(CROP_ALIASES, key=len, reverse=True)))


def positive_mentions(text, term):
    for match in re.finditer(re.escape(term), text):
        prefix = CLAUSE.split(text[:match.start()])[-1][-16:]
        suffix = CLAUSE.split(text[match.end():])[0][:12]
        if NEGATIVE_SUFFIX.search(suffix):
            continue
        # "不能排除" retains uncertainty rather than reversing it into a negative finding.
        if "不能排除" in prefix or "不排除" in prefix or not NEGATION.search(prefix):
            yield match.start()


def crop_mentions(text):
    return list(dict.fromkeys(CROP_ALIASES[match[0]] for match in CROP_PATTERN.finditer(text)
                             if match.start() in positive_mentions(text, match[0])))


def current_mention(text, term):
    mentions = list(re.finditer(re.escape(term), text))
    # A reply may first recall an old candidate, then explicitly rule it out.
    return bool(mentions) and mentions[-1].start() in positive_mentions(text, term)


def crop_in(text):
    matches = crop_mentions(text)
    return matches[0] if len(matches) == 1 else None


def current_basis(session):
    context, history = session["context"], session["history"]
    guidance = context.get("guidance")
    answered = guidance.get("answered_information", {}) if guidance else {}
    crop_text = answered.get("crop")
    crop = crop_in(crop_text) if crop_text else None
    crop_source = "user_report" if crop_text else None
    new_turns = max(0, session["revision"] - guidance["revision"]) if guidance else session["revision"]
    fresh = history[-new_turns * 2:] if new_turns else []
    for item in fresh:
        if item["role"] == "user":
            mentions = crop_mentions(item["content"])
            # An explicit rejection without a replacement must also override the image crop.
            if CROP_PATTERN.search(item["content"]):
                crop, crop_source = mentions[0] if len(mentions) == 1 else None, "user_report"
    candidates = context.get("candidates", [])
    top = candidates[0] if candidates else context.get("top_prediction", {})
    score = top.get("confidence", 0)
    gap = score - candidates[1]["confidence"] if len(candidates) > 1 else 1
    strong = bool(context.get("is_confident")) and score >= max(context.get("confidence_threshold", 0.5), 0.7) and gap > 0.1
    if crop_source is None and strong and top.get("crop"):
        crop, crop_source = top["crop"], "recognition"
    current_guidance = guidance and guidance["revision"] == session["revision"]
    analysis = guidance["analysis"] if current_guidance else next(
        (item["content"] for item in reversed(history) if item["role"] == "assistant"), "")
    care_text = analysis + "\n" + "\n".join(guidance.get("advice", [])) if current_guidance else analysis
    terms = (*DISEASES, *PESTS, *NUTRIENTS, *WATER_CAUSES)
    if top.get("condition") and not top.get("is_healthy"):
        terms = (top["condition"], *terms)
    found = [term for term in dict.fromkeys(terms) if current_mention(analysis, term)]
    # Keep the specific phrase rather than duplicating "病毒病" in "花叶病毒病".
    found = [term for term in found if not any(term != other and term in other for other in found)]
    causes = [RecommendationCause(name=term, source="analysis") for term in found]
    if not analysis and strong and not top.get("is_healthy") and top.get("condition") and crop == top.get("crop"):
        causes = [RecommendationCause(name=top["condition"], source="recognition", confidence=score)]
    healthy = (not causes and strong and crop == top.get("crop") and bool(top.get("is_healthy"))
               and (not analysis or bool(list(positive_mentions(analysis, "健康")))))
    return crop, crop_source, causes, care_text, healthy


def crop_matches(text, crop):
    if not text or not crop:
        return False
    exact = crop in crop_mentions(text) if crop in CROP_NAMES else bool(list(positive_mentions(text, crop)))
    return exact or any(
        list(positive_mentions(text, group)) and crop in members for group, members in CROP_GROUPS.items())


def cause_matches(causes, evidence):
    matched = []
    terms = []
    for cause in causes:
        variants = [cause.name, *(term for term in (*DISEASES, *PESTS) if term in cause.name)]
        hits = [term for term in dict.fromkeys(variants) if list(positive_mentions(evidence, term))]
        if hits:
            matched.append(cause.name)
            terms.extend(hits)
    return matched, list(dict.fromkeys(terms))


def product_match(product, crop, causes, care_text):
    attributes = product.attributes
    text = " ".join([product.name, product.title, product.description, *product.keywords])
    chemical = (product.category == "disease" or any(key in attributes for key in ("农药登记证号", "农药登记号")) or
                product.category in ("insect", "biological") and any(word in text for word in ("杀虫剂", "杀菌剂", "杀螨剂", "农药")))
    targets = attributes.get("防治对象", "")
    crop_text = attributes.get("适用作物") or attributes.get("适用对象") or ""
    matches, matched_terms, score = [], [], 0
    if chemical:
        registration = attributes.get("农药登记证号", attributes.get("农药登记号", ""))
        if not crop or not re.search(r"\bPD[0-9]{8}\b", registration, re.IGNORECASE):
            return None
        # Structured crop/target metadata takes priority over promotional title text.
        if not crop_matches(crop_text if crop_text else text, crop):
            return None
        evidence = targets if targets else text
        matches, matched_terms = cause_matches([cause for cause in causes if cause.name not in NUTRIENTS and cause.name not in WATER_CAUSES], evidence)
        if matches:
            names = CROP_NAMES.get(crop, (crop,))
            score = 50 + (20 if targets else 0) + (20 if any(name in crop_text for name in names) else 5 if crop_text else 0)
            score += 15 if any(name in product.title or name in product.name for name in names) else 0
    elif product.category == "fertilizer":
        components = attributes.get("主要成分") or text
        if not crop or crop_text and not crop_matches(crop_text, crop):
            return None
        matches = [cause.name for cause in causes if cause.name in NUTRIENTS and list(positive_mentions(components, NUTRIENTS[cause.name]))]
        if matches:
            score = 50
            matched_terms = [NUTRIENTS[name] for name in matches]
    else:
        matches, matched_terms = cause_matches([cause for cause in causes if any(term in cause.name for term in PESTS)], text)
        if product.category == "irrigation":
            matches += [cause.name for cause in causes if cause.name in ("缺水", "水分不足", "干旱") and
                        any(word in text for word in ("浇水", "滴灌", "灌溉", "喷壶"))]
        if matches:
            score = 40
            matched_terms = matched_terms or list(matches)
    if matches:
        phrase = "、".join(matches)
        reason = f"商品资料包含“{'、'.join(matched_terms)}”，与当前“{phrase}”候选相关。"
        if crop:
            reason += f"选购时请确认适用于{crop}。"
        return score, RecommendedProduct(product=product, reason=reason, matched_causes=matches, matched_terms=matched_terms, match_type="cause")
    if product.category == "tools" and any(list(positive_mentions(care_text, action)) for action in ("剪除", "剪掉", "修剪", "摘除")):
        if any(word in product.name for word in ("修枝剪", "修剪剪", "园艺剪", "剪枝剪")) and "电动" not in product.name:
            return 20, RecommendedProduct(product=product, reason="当前建议包含修剪或清理受影响叶片，可用于相关园艺操作。", match_type="care")
    return None


def recommend_products(identifier, session, catalog, limit=3):
    crop, crop_source, causes, care_text, healthy = current_basis(session)
    result = ProductRecommendations(recognition_id=identifier, revision=session["revision"],
        crop=crop, crop_source=crop_source, causes=causes, status="needs_information",
        message="请先补充作物和症状，明确当前可能病因后再匹配商品。")
    if healthy:
        result.status, result.message = "not_required", "当前没有明确的防治商品需求，可继续观察植物变化。"
        return result
    if not causes or not crop:
        return result
    products = catalog.snapshot()
    ranked = [match for product in products if (match := product_match(product, crop, causes, care_text))]
    ranked.sort(key=lambda match: (-match[0], match[1].product.id))
    result.products = [item for _, item in ranked[:limit]]
    if result.products:
        result.status, result.message = "ready", "已根据当前可能病因和管理建议匹配商品，供选购参考。"
    else:
        result.status, result.message = "no_matches", "现有商品库中暂无与当前病因和作物匹配的商品。"
    return result
