"""The made-up people, places and passwords of the demonstration."""

import os
from dataclasses import dataclass
from uuid import UUID, uuid5

NAMES = UUID("5e1f0f6e-3b0c-4a53-9c5e-0d1c4a7b2d11")
# Set only for the public demonstration. See public/README.md.
PUBLIC = os.environ.get("DI_CARE_DEMO_ORIGIN")
ORIGIN = PUBLIC or "http://127.0.0.1:8765"
ISSUER = (PUBLIC or "http://127.0.0.1:8080") + "/realms/di-care-demo"


def made(name: str) -> UUID:
    """The same name always gives the same id."""
    return uuid5(NAMES, name)


@dataclass(frozen=True)
class Person:
    """`role` is held at every centre."""

    login: str
    made_up: str
    role: str
    does: str

    @property
    def id(self) -> UUID:
        return made(f"person/{self.login}")

    @property
    def name(self) -> str:
        return f"{self.made_up} (made up)"

    @property
    def password(self) -> str:
        return f"demo-login-{self.login}"

    @property
    def otp(self) -> str:
        return f"synthetic-otp-{self.login}"


PEOPLE = (
    Person(
        "nurse", "Anjali Pillai", "capture", "Prepares, starts, scans and ends sessions"
    ),
    Person(
        "technician",
        "Suresh Kamble",
        "technician",
        "Readings, faults and running sessions",
    ),
    Person(
        "manager",
        "Farida Sheikh",
        "manager",
        "Weekly report, follow-ups, phones and tablets",
    ),
    Person("warehouse", "Mohan Gowda", "warehouse", "Receives, labels and sends stock"),
    Person("checker", "Lata Bhosale", "checker", "Decides on corrections of the stock"),
    Person(
        "billing", "Deepak Arora", "billing", "Invoices, bills, rates and scheme files"
    ),
    Person("approver", "Nandini Rao", "approver", "Approves bills and rates"),
    Person(
        "medical",
        "Dr Leela Menon",
        "medical",
        "Decides on the reuse of dialyzers, and plays the clinical witness",
    ),
    Person("water", "Joseph Dsouza", "release", "Releases a water loop"),
    Person("auditor", "Ritu Saxena", "auditor", "Searches who did what"),
    Person("headoffice", "Vikram Chauhan", "headoffice", "Compares all centres"),
    Person(
        "admin",
        "Rohan Sethi",
        "admin",
        "Gives access and names centres, and plays the installer",
    ),
    Person("admin2", "Tara Bose", "admin", "The second administrator"),
)
BY_LOGIN = {person.login: person for person in PEOPLE}


@dataclass(frozen=True)
class Centre:
    """How this centre does. Each one has another story to find."""

    code: str
    name: str
    colour: str
    story: str
    # Out of 100 sessions.
    typed: int = 4
    unrecorded: int = 1
    missed: int = 4
    reuse: bool = True
    # It scans less each week.
    declines: bool = False
    # What the main meter counts on a day, in kWh.
    power: int = 110
    # Sessions that end early, and shifts short of staff.
    shortened: int = 4
    short_staffed: int = 6
    # How often one station breaks on a day, and the most hours until it is back.
    breaks: int = 5
    repair: int = 8
    # What this centre types each month, as parts of 100, and whether it did last month.
    adequate: int = 84
    catheters: int = 6
    trained: int = 92
    infected: bool = False
    lab_tests: int = 2
    typed_last: bool = True
    # Tubing is only filled up to this number each week. None means a full delivery.
    tubing_up_to: int | None = None
    # Days until its saline expires.
    saline_days: int = 500

    @property
    def id(self) -> UUID:
        return made(f"site/{self.code}")

    @property
    def entity(self) -> UUID:
        return made(f"entity/{self.code}")


CENTRES = (
    Centre("DEMO-1", "Banyan (made up)", "#103d39", "Runs well"),
    Centre(
        "DEMO-2", "Coral (made up)", "#7a2e1f", "Scans less from week to week",
        typed=5, unrecorded=4, declines=True, trained=71, tubing_up_to=76,
    ),
    Centre(
        "DEMO-3", "Dune (made up)", "#5a4310", "Tubing is missing at each count",
        reuse=False, lab_tests=1, catheters=21, infected=True,
    ),
    Centre(
        "DEMO-4", "Ember (made up)", "#5b2a86",
        "One water loop is on hold, and repairs take long",
        breaks=22, repair=70,
    ),
    Centre(
        "DEMO-5", "Fern (made up)", "#1f4e79", "Many patients do not come",
        missed=16, reuse=False, power=128, shortened=11, short_staffed=30,
        adequate=66, typed_last=False, saline_days=75,
    ),
)  # fmt: skip
