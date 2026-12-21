"""The identity store's whole interface. Nothing else in the codebase touches identity data.

  store(...)        encrypt one identifying value with the patient's own key and keep it
  read(...)         the audited way out: who, what, when and why are logged in the same step
  age_at_draw(...)  the date-of-birth rule (ADR 0001), in its only home

Model, scoring and API code never import this module, and their database users couldn't
use it anyway: they have no access to the identity schema.
"""
from dataclasses import dataclass
from datetime import date, datetime

from helios import keys
from helios.secret import Secret

INGEST = "pipeline:ingest"


def _context(patient_ref, source, field, item):
    return f"{patient_ref}|{source}|{field}|{item}"


def store(conn, patient_ref: str, source: str, field: str, value: Secret, item: str = ""):
    wrapped = conn.execute("SELECT identity.patient_key(%s, %s)",
                           (patient_ref, keys.wrap(keys.new_data_key()))).fetchone()[0]
    ciphertext = keys.encrypt(keys.unwrap(wrapped), value.reveal(), _context(patient_ref, source, field, item))
    conn.execute("SELECT identity.store(%s, %s, %s, %s, %s)", (patient_ref, source, field, item, ciphertext))


def read(conn, patient_ref: str, source: str, field: str, actor: str, purpose: str) -> dict:
    """Returns {item: Secret}. The read is logged before anything is returned."""
    out = {}
    for item, wrapped, ciphertext in conn.execute(
            "SELECT * FROM identity.read(%s, %s, %s, %s, %s)", (patient_ref, source, field, actor, purpose)):
        out[item] = Secret(keys.decrypt(keys.unwrap(wrapped), ciphertext, _context(patient_ref, source, field, item)))
    return out


@dataclass(frozen=True)
class AgeAtDraw:
    years: float
    unconfirmed: bool   # the questionnaire or the EHR disagrees with the order by over a year


def _age(born: date, on: date) -> float:
    return (on - born).days / 365.25


def _whole_years(born: date, on: date) -> int:
    return on.year - born.year - ((on.month, on.day) < (born.month, born.day))


def age_at_draw(conn, patient_ref: str, drawn_at: datetime) -> AgeAtDraw:
    """ADR 0001: the order's date of birth wins. The questionnaire's date and the EHR's recorded
    age only check it: a disagreement over a year marks the age unconfirmed for the clinician."""
    why = "compute age at draw"
    order_dob = read(conn, patient_ref, "order", "date_of_birth", INGEST, why)[""]
    born = date.fromisoformat(order_dob.reveal())
    unconfirmed = False

    for q_dob in read(conn, patient_ref, "questionnaire", "date_of_birth", INGEST, why).values():
        if abs(_age(born, drawn_at.date()) - _age(date.fromisoformat(q_dob.reveal()), drawn_at.date())) > 1:
            unconfirmed = True
    for recorded_on, ehr_age in read(conn, patient_ref, "ehr", "age_years", INGEST, why).items():
        if abs(_whole_years(born, date.fromisoformat(recorded_on)) - int(ehr_age.reveal())) > 1:
            unconfirmed = True

    return AgeAtDraw(round(_age(born, drawn_at.date()), 2), unconfirmed)
