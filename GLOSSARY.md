# Helios

Helios turns a lab's protein measurements from an at-home blood draw into a biological age that a clinic reviews with its patient. These are the words this repo uses, and the ones it avoids.

## Clinics and patients

**Clinic**:
A Helios customer (a longevity practice, telehealth group or med spa) that orders kits for its patients. Every patient belongs to exactly one clinic.
_Avoid_: customer, tenant, practice

**Patient**:
A person a clinic ordered a kit for, known everywhere outside the identity store only by a patient reference. Someone who moves to another clinic becomes a new patient there; their history stays with the first clinic.
_Avoid_: user, subject, participant

**Patient reference**:
The opaque ID (like `PT-1014`) that links a patient's measurements to their identity without revealing it.
_Avoid_: patient ID, MRN

**Order**:
A clinic's request for a kit for one patient. It is the record of who the patient is, which clinic they belong to, and their date of birth.
_Avoid_: requisition, signup

**Questionnaire**:
The intake form a patient fills in themselves: lifestyle, self-reported conditions and medications, and their own date of birth. A questionnaire with no order behind it belongs to nobody we serve.
_Avoid_: intake, survey

**EHR observation**:
One clinical reading (blood pressure, HbA1c, age and so on) sent from the clinic's own medical-record system.
_Avoid_: EHR record, chart

**Identifying details**:
Anything that points to a real person: name, email, date of birth, and every free-text field.
_Avoid_: PII (too narrow), personal data

**Free text**:
Any field a person typed in their own words, which can contain anything, such as phone numbers, other people's names and family history.
_Avoid_: notes, comments

## Lab and deliveries

**Lab**:
The third-party partner that runs the assay and writes deliveries into Helios's storage.
_Avoid_: vendor, provider

**Delivery**:
One drop from the lab: a manifest and the files it lists, such as D1.
_Avoid_: batch, upload, drop

**Manifest**:
The lab's list of a delivery's files, with each file's size and fingerprint.
_Avoid_: index, header

**Complete delivery**:
A delivery whose manifest and every file the manifest lists have all arrived and match their declared size and fingerprint.
_Avoid_: finished upload

**Failed delivery**:
A delivery that will not be processed, either malformed or never completed, kept where a person can see why.
_Avoid_: error, dead letter

**Plate**:
One tray of wells run together through the assay, each with its own calibration curve.
_Avoid_: run, batch

**Reagent lot**:
One manufacturing batch of the assay's chemistry. Changing lots can shift measurements.
_Avoid_: kit lot, batch

**Well**:
One position on a plate, holding a patient sample, a reference material, or nothing.
_Avoid_: slot, position

**Failed well**:
A well that held a patient sample but did not pass the lab's quality check, so it has no measurements at all.
_Avoid_: missing sample

## Draws and samples

**Draw**:
One at-home blood collection by a patient at one time. Patients draw again every few months.
_Avoid_: test, visit, collection

**Sample**:
The lab's record of what one well held in one delivery. The same draw or reference material gets a different sample ID in every well.
_Avoid_: specimen, tube

**Reference material**:
One of 16 fixed materials put on every plate. Since it is the same material everywhere, any difference in its readings between plates is technical, not biological.
_Avoid_: control, standard

**Hemolysed sample**:
A sample whose red blood cells broke down, usually from slow transit, which distorts its protein readings.
_Avoid_: damaged sample

**Transit time**:
The time from a patient's draw to the lab receiving the sample.
_Avoid_: shipping time

## Measurements

**Analyte**:
One of the 1,000 proteins the panel measures.
_Avoid_: protein, marker, feature

**Panel**:
The fixed set of analytes every delivery measures.
_Avoid_: assay version

**Measurement**:
One analyte's value in one well, in one unit.
_Avoid_: reading, datapoint

**Signal (SIG)**:
The instrument's background-referenced reading for an analyte. Present in every well that passed quality check, and can be negative.
_Avoid_: raw value, intensity

**Concentration (pgML)**:
How much of an analyte is in the blood, in picograms per millilitre, read off the plate's calibration curve. Present only above the lower limit.
_Avoid_: level, amount

**Lower limit (LLOD)**:
The smallest concentration the lab reports for an analyte. Below it the concentration is left blank.
_Avoid_: detection threshold

**Upper limit (ULOD)**:
The largest concentration the calibration curve can be trusted for. Values above it are still reported, but are unreliable.
_Avoid_: max, ceiling

**Saturated measurement**:
A measurement whose signal sits within 5% of the calibration curve's ceiling, so its concentration looks real but is compressed and wrong.
_Avoid_: overflow, clipped

**Blank reason**:
Why a concentration is missing: below the lower limit, a failed well, or an empty well. A blank is never zero.
_Avoid_: null, missing value

## Results

**Chronological age**:
The patient's age on the day of the draw, worked out from their date of birth.
_Avoid_: real age, actual age

**Biological age**:
The age the patient's proteins look like, as predicted by an age model.
_Avoid_: protein age, bio age, score

**Age gap**:
Biological age minus chronological age. Positive means the proteins look older than the person is.
_Avoid_: age delta, acceleration

**Age model**:
One fixed, versioned predictor of age from analytes, such as age-v1.
_Avoid_: clock, algorithm, AI

**Research cohort**:
The 400 de-identified study participants used to train the age model and to rank age gaps. Its people are participants, never patients.
_Avoid_: training set, population

**Participant**:
A person in the research cohort. Never a clinic's patient.
_Avoid_: patient, subject

**Percentile**:
Where a patient's age gap ranks among one fixed version of the research cohort.
_Avoid_: rank, score

**Result**:
One patient's draw as read by one age model version: a biological age, or "not measurable" when the well failed. Once stored, a result never changes.
_Avoid_: score, prediction, report

**Report**:
Everything a clinic sees about one patient: current result, trajectory across draws, comparability and quality.
_Avoid_: dashboard, summary

**Model version**:
One trained age model, frozen in its own file (like `models/age-v1.json`) and never retrained under the same name. Every result names the version that produced it.
_Avoid_: model run, checkpoint

**Cohort version**:
One fixed copy of the research cohort, named by its file's fingerprint (like `cohort-f7736035681b`). Percentiles rank against the version a model was trained on, so they never drift as the cohort grows.
_Avoid_: reference population, norms

**Plate offset**:
How many years a plate's reference materials read from the same materials on the baseline delivery (D1), as one model version sees them: the median over the 16 materials. Technical, never biology.
_Avoid_: plate drift, batch effect, correction

**Backfill**:
Giving every existing draw a result from a new model version, added alongside the old results, never replacing them.
_Avoid_: recompute, migration, rescore

**Comparable draws**:
Two draws whose plate offsets are within 1.5 years of each other, so they were measured alike. Only then can a change between them be reported.
_Avoid_: consistent, valid

**Change**:
A difference in age gap of 3 years or more between two comparable draws. Anything smaller is no change.
_Avoid_: trend, improvement, decline

**Low confidence**:
A result that stands but may not be trustworthy: a hemolysed or slow-transit sample, or reference materials reading more than 1.5 years away from the first delivery.
_Avoid_: warning, unreliable

**Not measurable**:
What the clinic sees for a failed well: "we could not measure this", never a number or a zero.
_Avoid_: missing, error, zero

**Age unconfirmed**:
A flag on a result when the questionnaire or EHR disagrees with the order's date of birth by more than a year.
_Avoid_: age conflict, bad DOB
