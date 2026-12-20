# A patient belongs to one clinic, and a move makes a new patient

Clinics expect their patients to stay invisible to each other, so every patient, draw and result belongs to exactly one clinic, the one that ordered the kit. When a person moves to another clinic, the new clinic's order creates a new patient there, and the old history stays with the first clinic. A transfer would need the patient's explicit consent and is out of scope. We chose this over one patient across clinics, which gives a longer trajectory but lets a clinic see data another clinic ordered, and makes isolation a matter of filtering rows rather than of ownership.

## Basis in practice

Lab results go only to authorized persons, the ordering provider and the patient on request (CLIA, 42 CFR 493.1291(f) and (l)). Helios is each clinic's HIPAA business associate and may use a clinic's data only as that clinic's contract permits (45 CFR 164.504(e)), which does not cover handing it to another clinic. HIPAA does let providers share records for treatment, so a transfer is possible, but the patient or the clinics start it, not Helios.
