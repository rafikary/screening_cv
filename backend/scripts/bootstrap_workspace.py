"""Create the development workspace required by organization-scoped API calls."""

import argparse
import asyncio

from sqlalchemy import select

from app.core.database import SessionFactory, dispose_database_engine
from app.models.organization import Organization
from app.models.user import User


async def bootstrap_workspace(name: str, slug: str, email: str) -> tuple[int, int]:
    if SessionFactory is None:
        raise RuntimeError("DATABASE_URL is not configured")

    async with SessionFactory() as session:
        organization = await session.scalar(
            select(Organization).where(Organization.slug == slug)
        )
        if organization is None:
            organization = Organization(name=name, slug=slug)
            session.add(organization)
            await session.flush()

        user = await session.scalar(
            select(User).where(
                User.organization_id == organization.id,
                User.email == email,
            )
        )
        if user is None:
            user = User(
                organization_id=organization.id,
                email=email,
                full_name="Local Workspace Admin",
                role="admin",
            )
            session.add(user)
            await session.flush()

        await session.commit()
        return organization.id, user.id


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", default="CV Screening Workspace")
    parser.add_argument("--slug", default="cv-screening-default")
    parser.add_argument("--email", default="admin@cv-screening.local")
    return parser.parse_args()


async def main() -> None:
    args = parse_args()
    organization_id, user_id = await bootstrap_workspace(args.name, args.slug, args.email)
    print(f"Workspace ready: organization_id={organization_id}, user_id={user_id}")
    await dispose_database_engine()


if __name__ == "__main__":
    asyncio.run(main())
