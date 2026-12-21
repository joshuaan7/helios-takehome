"""The clinic API: two GETs, no UI.

  GET /patients/{patient_ref}/report[?model=age-v2]   current age, trajectory, comparisons, QC
  GET /results/{result_id}                            one result, which never changes, with provenance

A request names its clinic with its secret key in the X-Clinic-Key header. The key is handed to
the database, which decides what the request can see (db/50_api.sql). Another clinic's patient
and a patient who doesn't exist come back as the same 404, byte for byte.
"""
from fastapi import FastAPI, Header
from fastapi.responses import JSONResponse

from helios import db, pipeline, report

app = FastAPI(title="Helios clinic API", docs_url=None, redoc_url=None, openapi_url=None)

NOT_FOUND = JSONResponse({"error": "not_found"}, status_code=404)
UNAUTHORIZED = JSONResponse({"error": "unknown_clinic_key"}, status_code=401)


def as_clinic(conn, key):
    """Hand the database this request's clinic key, for this transaction only. Returns the clinic,
    or None when the key is unknown."""
    conn.execute("SELECT set_config('helios.clinic_key', %s, true)", (key or "",))
    return conn.execute("SELECT api.clinic()").fetchone()[0]


def _serve(key, fetch):
    with db.connect("api") as conn, conn.transaction():
        if as_clinic(conn, key) is None:
            return UNAUTHORIZED
        body = fetch(conn)
    return NOT_FOUND if body is None else JSONResponse(body)


@app.get("/patients/{patient_ref}/report")
def patient_report(patient_ref: str, model: str = pipeline.LIVE_MODEL,
                   x_clinic_key: str | None = Header(default=None)):
    return _serve(x_clinic_key, lambda conn: report.patient_report(conn, patient_ref, model))


@app.get("/results/{result_id}")
def single_result(result_id: str, x_clinic_key: str | None = Header(default=None)):
    return _serve(x_clinic_key, lambda conn: report.single_result(conn, result_id))
