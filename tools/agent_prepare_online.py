"""Prepare narrow, auditable patches against the current online files."""
import ast
import hashlib
from pathlib import Path

root = Path('/home/ubuntu/RearEnd')
stage = root / '.agent-stage-20261112'

def read_checked(path, expected):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise RuntimeError(f'Changed since inspection: {path.name}')
    return data.decode('utf-8')

deepseek = read_checked(root / 'Chat/deepseek.py', '8695bbf2beb85d2faf5d305bade7bf7b8b96351cd54fdfd35910078b077d60e1')
assert 'async def complete_tools(' not in deepseek
deepseek = 'import re\n' + deepseek + '\n' + (stage / 'method.txt').read_text('utf-8')
ast.parse(deepseek)
(stage / 'deepseek_patched.py').write_text(deepseek, encoding='utf-8')

main = read_checked(root / 'API/main.py', '699459160a8d59cd94156c0f5181163642676d88ebe8a78a1724f3637ee1b7d2')
def replace_once(source, before, after):
    if source.count(before) != 1:
        raise RuntimeError('Missing or ambiguous integration anchor: ' + before)
    return source.replace(before, after, 1)

main = replace_once(main, 'from API.routes import chat, community,', 'from API.routes import agent, chat, community,')
main = replace_once(main, 'from Chat.deepseek import DeepSeekClient', 'from Agent.service import AgentService\nfrom Chat.deepseek import DeepSeekClient')
main = replace_once(main, '            await chat_service.initialize()\n', '            await chat_service.initialize()\n            agent_service = AgentService(settings, chat_service, market_service, application.state.product_catalog)\n            await agent_service.initialize()\n            application.state.agent = agent_service\n')
main = replace_once(main, '    application.include_router(community.router)\n', '    application.include_router(community.router)\n    application.include_router(agent.router)\n')
ast.parse(main)
(stage / 'main_patched.py').write_text(main, encoding='utf-8')
print('Prepared narrowly scoped patches against inspected online files.')
