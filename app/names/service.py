"""Read the names that this place uses."""

from sqlalchemy import text

from app.identity.access import Access, Binding
from app.identity.scope import scoped_transaction
from app.names.contracts import NamedAsset, NamedPerson, Names


def read_names(access: Access, subject: str, binding: Binding) -> Names:
    access.read(subject, binding, "site.read")
    with scoped_transaction(access.engine, binding.scope) as conn:
        people = conn.execute(
            text("""SELECT principal_id AS person_id, person_name AS name,
                           relation AS role FROM public.colleagues()""")
        )
        assets = conn.execute(
            text("""SELECT asset_id, kind, name FROM public.asset_name
                    ORDER BY kind, name, asset_id""")
        )
        return Names(
            people=tuple(NamedPerson(**row) for row in people.mappings()),
            assets=tuple(NamedAsset(**row) for row in assets.mappings()),
        )
