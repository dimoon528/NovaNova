from abc import ABC, abstractmethod
from uuid import UUID

from app.models.client import Client
from app.schemas.client import ClientCreate, ClientUpdate


class ClientRepository(ABC):
    @abstractmethod
    async def create(self, data: ClientCreate) -> Client:
        ...

    @abstractmethod
    async def get_by_id(self, client_id: UUID) -> Client | None:
        ...

    async def find_by_name(self, name: str) -> Client | None:
        """Case-insensitive exact match, then fuzzy similar business client."""
        from app.clients.classification import is_business_client
        from difflib import SequenceMatcher

        target = (name or "").strip().casefold()
        if not target:
            return None
        clients = await self.list_all(limit=1000)
        exact = None
        best: tuple[float, Client] | None = None
        for client in clients:
            if not is_business_client(client):
                continue
            client_name = (getattr(client, "name", "") or "").strip()
            folded = client_name.casefold()
            if folded == target:
                exact = client
                break
            if target in folded or folded in target:
                score = 0.9
            else:
                score = SequenceMatcher(None, target, folded).ratio()
            if score >= 0.72 and (best is None or score > best[0]):
                best = (score, client)
        if exact is not None:
            return exact
        return best[1] if best else None

    @abstractmethod
    async def get_or_create_with_id(
        self,
        client_id: UUID,
        *,
        name: str,
        description: str | None = None,
        metadata: dict | None = None,
    ) -> Client:
        ...

    @abstractmethod
    async def list_all(self, skip: int = 0, limit: int = 100) -> list[Client]:
        ...

    @abstractmethod
    async def update(self, client_id: UUID, data: ClientUpdate) -> Client | None:
        ...

    @abstractmethod
    async def delete(self, client_id: UUID) -> bool:
        ...
