"""Run the deploy agent: ``python -m nimbora.agent``."""

import uvicorn

from nimbora.agent.app import create_agent_app
from nimbora.core.config import get_settings

if __name__ == "__main__":
    settings = get_settings()
    uvicorn.run(
        create_agent_app(settings), host=settings.agent_listen_host, port=8700, access_log=False
    )
