"""HTML client for Enpal Box using existing HTML parser"""
import asyncio
import logging
from typing import Dict, Optional
import aiohttp

from ..utils import parse_enpal_html_sensors, parse_firmware_version
from .base import EnpalApiClient

_LOGGER = logging.getLogger(__name__)


class EnpalHtmlClient(EnpalApiClient):
    """HTML parser client for Enpal Box (legacy/fallback mode)"""
    
    def __init__(self, base_url: str, session: Optional[aiohttp.ClientSession] = None):
        """
        Initialize HTML client.
        
        Args:
            base_url: Base URL of Enpal Box (e.g., http://192.168.1.100)
            session: Shared session of Home Assistant. Without one (tests,
                scripts) the client opens and closes a session of its own.
        """
        self.base_url = base_url.rstrip('/')
        self._shared_session = session
        self.session: Optional[aiohttp.ClientSession] = None
        self.connected: bool = False
        # Firmware version parsed from the last fetched page (e.g. "8.51.0").
        self.firmware_version: str | None = None
    
    async def connect(self) -> bool:
        """
        Establish HTTP session.
        
        Returns:
            True (HTTP doesn't need explicit connection)
        """
        if self.session is None or self.session.closed:
            self.session = self._shared_session or aiohttp.ClientSession()
        self.connected = True
        _LOGGER.info("[Enpal HTML Client] HTTP session ready for %s", self.base_url)
        return True
    
    async def fetch_data(self) -> Dict:
        """
        Fetch data from Enpal Box via HTTP and parse HTML.
        
        Returns:
            Dictionary with 'sensors' key containing List[Dict[str, Any]]
            
        Raises:
            RuntimeError: If not connected
            aiohttp.ClientError: If the request fails or the box answers
                with another status than 200 (logged by the coordinator)
        """
        if not self.connected:
            raise RuntimeError("Not connected to Enpal Box")

        url = f"{self.base_url}/deviceMessages"
        _LOGGER.debug("[Enpal HTML Client] Fetching HTML from %s", url)

        async with self.session.get(url, timeout=30) as resp:
            if resp.status != 200:
                raise aiohttp.ClientResponseError(
                    resp.request_info, resp.history, status=resp.status,
                    message=f"HTTP {resp.status} from {url}",
                )
            html = await resp.text()

        self.firmware_version = parse_firmware_version(html)
        # Parsing some 300 rows with BeautifulSoup takes noticeable CPU time:
        # keep it off the event loop.
        sensors = await asyncio.get_running_loop().run_in_executor(
            None, parse_enpal_html_sensors, html
        )
        _LOGGER.debug("[Enpal HTML Client] Parsed %d sensors from HTML", len(sensors))

        return {
            'sensors': sensors,
            'source': 'html',
        }
    
    async def close(self) -> None:
        """Close HTTP session"""
        self.connected = False
        
        # Never close the shared session of Home Assistant.
        if self.session is not None and self.session is not self._shared_session:
            await self.session.close()
        self.session = None
        
        _LOGGER.info("[Enpal HTML Client] Session closed")
    
    def is_connected(self) -> bool:
        """Check if session is ready"""
        return self.connected
