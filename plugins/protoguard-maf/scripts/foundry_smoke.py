"""Run a stored ProtoGuard workflow with MAF agents on an Azure AI Foundry model (one real run).

    python scripts/foundry_smoke.py <stored workflow folder> <briefs.json> [--model gpt-5.4]
        [--endpoint https://<resource>.openai.azure.com/openai/v1]

Sign-in is the Azure CLI login (az login); AZURE_CONFIG_DIR picks the login folder.
Prints every admitted message as it is admitted, then the result.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from protoguard_maf import ProtoGuardBuilder, load_workflow  # noqa: E402


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('workflow')
    ap.add_argument('briefs')
    ap.add_argument('--model', default='gpt-5.4')
    ap.add_argument('--endpoint', required=True, help='https://<resource>.openai.azure.com/openai/v1')
    args = ap.parse_args()

    from azure.identity.aio import AzureCliCredential, get_bearer_token_provider
    from agent_framework.openai import OpenAIChatCompletionClient

    credential = AzureCliCredential()
    token = get_bearer_token_provider(credential, 'https://cognitiveservices.azure.com/.default')
    client = OpenAIChatCompletionClient(args.model, api_key=token, base_url=args.endpoint)

    briefs = json.loads(Path(args.briefs).read_text(encoding='utf-8-sig'))
    team = (ProtoGuardBuilder(load_workflow(args.workflow))
            .chat_client(client)
            .briefs({k: v for k, v in briefs.items() if k != '_shared'}, shared=briefs.get('_shared', ''))
            .build())
    async for event in team.run('start', stream=True):
        data = getattr(event, 'data', None)
        if getattr(event, 'type', '') == 'output' and isinstance(data, str):
            print(data if not data.startswith('{') else json.dumps(json.loads(data), indent=2, ensure_ascii=False)[:3000],
                  flush=True)
    await credential.close()


if __name__ == '__main__':
    asyncio.run(main())
