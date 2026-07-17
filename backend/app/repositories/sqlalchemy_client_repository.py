from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.classification import is_business_client
from app.models.client import Client
from app.repositories.client_repository import ClientRepository
from app.schemas.client import ClientCreate, ClientUpdate


class SQLAlchemyClientRepository(ClientRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(self, data: ClientCreate) -> Client:
        client = Client(
            name=data.name,
            description=data.description,
            metadata_=data.metadata,
        )
        self._session.add(client)
        await self._session.flush()
        await self._session.refresh(client)
        return client

    async def get_by_id(self, client_id: UUID) -> Client | None:
        return await self._session.get(Client, client_id)

    async def find_by_name(self, name: str) -> Client | None:
        from difflib import SequenceMatcher

        from app.clients.classification import is_business_client

        target = (name or "").strip()
        if not target:
            return None
        result = await self._session.execute(
            select(Client)
            .where(func.lower(Client.name) == target.casefold())
            .order_by(Client.created_at.desc())
        )
        for client in result.scalars().all():
            if is_business_client(client):
                return client

        # Fuzzy: substring / similarity among recent business clients
        like = f"%{target.casefold()}%"
        fuzzy_result = await self._session.execute(
            select(Client)
            .where(func.lower(Client.name).like(like))
            .order_by(Client.created_at.desc())
            .limit(20)
        )
        for client in fuzzy_result.scalars().all():
            if is_business_client(client):
                return client

        all_result = await self._session.execute(
            select(Client).order_by(Client.created_at.desc()).limit(200)
        )
        best: tuple[float, Client] | None = None
        target_cf = target.casefold()
        for client in all_result.scalars().all():
            if not is_business_client(client):
                continue
            folded = (client.name or "").strip().casefold()
            if not folded:
                continue
            score = SequenceMatcher(None, target_cf, folded).ratio()
            if score >= 0.72 and (best is None or score > best[0]):
                best = (score, client)
        return best[1] if best else None

    async def get_or_create_with_id(
        self,
        client_id: UUID,
        *,
        name: str,
        description: str | None = None,
        metadata: dict | None = None,
    ) -> Client:
        existing = await self.get_by_id(client_id)
        if existing is not None:
            return existing
        client = Client(
            id=client_id,
            name=name,
            description=description,
            metadata_=metadata,
        )
        self._session.add(client)
        await self._session.flush()
        await self._session.refresh(client)
        return client

    async def list_all(self, skip: int = 0, limit: int = 100) -> list[Client]:
        result = await self._session.execute(
            select(Client).offset(skip).limit(limit).order_by(Client.created_at.desc())
        )
        return list(result.scalars().all())

    async def update(self, client_id: UUID, data: ClientUpdate) -> Client | None:
        client = await self.get_by_id(client_id)
        if client is None:
            return None
        update_data = data.model_dump(exclude_unset=True)
        metadata = update_data.pop("metadata", None)
        for field, value in update_data.items():
            setattr(client, field, value)
        if metadata is not None:
            client.metadata_ = metadata
        await self._session.flush()
        await self._session.refresh(client)
        return client

    async def delete(self, client_id: UUID) -> bool:
        client = await self.get_by_id(client_id)
        if client is None:
            return False
        await self._session.delete(client)
        await self._session.flush()
        return True
