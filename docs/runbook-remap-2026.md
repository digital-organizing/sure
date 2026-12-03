# Runbook: recode the 2026 questionnaires to the AHS codebook

Switch the VCT and Outreach questionnaires to the codes of
`SURE_Codebook_Questions_2026.xlsx`. The changes come from an Excel sheet that AHS
confirms first. The codebook, the proposal sheet and the prod questionnaire export it
was made from are in `docs/remap-2026/`. The sheet and the command are described in `sure/remap.py` and
`sure/management/commands/remap_questionnaire.py`.

What changes in one transaction:

- question codes (`SEDFACT-GENDER` → `GENDER`, …) and option codes (gender 1 = Woman, 2 = Man, …)
- every stored client and consultant answer, codes of removed options included
  (old 99 "Don't want to say" → 97, old 97 "Not sure" → 98)
- report fields that refer to a question code or option codes
- three VCT questions are split at their wording change on 1 June 2026: older answers
  move to the archived `PARTNERSGENDER_2026A`, `PRACTICES_2026A` and `SUFORM_2026A`

The release also renames the codes the app uses in its code, so **the deploy and the
recode belong together**:

| Code in the app | Used for | File |
| --- | --- | --- |
| `GENDER`, `SEX` (1 = Woman/Female, 2 = Man/Male) | gender on report forms | `sure/report_forms.py` |
| `CONSULTANT_reminder` | SMS reminders | `sure/reminder.py` |
| `BIRTHYEAR`, `SEX` | lab order prefill | `frontend/src/components/LabComponent.vue` |

Between the deploy and the commit, these features find no question. Keep that gap to
a few minutes.

## Before the day

1. **AHS confirms the sheet.** Send `SURE_Remap_2026_proposal.xlsx`. The Note column
   explains each change and lists the open points. Save the confirmed version as
   `SURE_Remap_2026_confirmed.xlsx`.
   - If AHS renames a code the app uses (table above), change it in the code too.
     The dry run warns when one of these codes would not exist.
2. **No questionnaire edits in the admin** from the proposal until the switch. Every
   new option or question has to be in the sheet, otherwise `apply` refuses with
   "code … is missing in the sheet". Add the missing rows, or write a new sheet with
   `remap_questionnaire template` and copy the confirmed codes into it.
3. **Check SSH access** to `debian@100.72.0.35` (it failed on 25 Nov 2026 with
   "Permission denied (publickey)", it worked on 3 Dec).
4. **Rehearse on a copy of prod.** Restore a prod backup into a local database, run
   the dry run and the commit with the confirmed sheet, and note how long the commit
   takes (~1 million answers). Check the report:
   - only `WARNING` lines you expect (there should be none)
   - the split lines `… answers before 2026-06-01 … moved to the archived …`
   - Outreach `SUBSTANCEUSE-FORM`: Outreach added "smoked" on 26 May 2026. If it has
     answers from before 26 May 16:39, decide with AHS whether to split it too
     (`Split at` + `Code before split` in the sheet).
5. **Staging:** merging into `dev` deploys staging with the new code names, while
   staging still has the old codes. Recode staging right after that deploy with
   `docs/remap-2026/SURE_Remap_2026_staging_2026-12-03.xlsx` (dry run, then
   `--commit`, as on prod). Staging has an older questionnaire version, so its
   options were matched to the proposal by text, not by code (its PHQ-4 options are
   1-4 where prod has 0-3). Options only on staging keep their code. "Snorted and
   injected" in VCT `SUBSTANCEUSE-FORM` gets the free code 4 (apply refuses to merge
   two options into one code). The dry run passed on 3 Dec. If staging was
   edited after 3 Dec, the dry run refuses the sheet: run `template` again.
   `docs/remap-2026/SURE_Remap_2026_prod_2026-12-03.xlsx` is the proposal on a
   fresh prod template (same decisions, current answer counts); nothing was added on
   prod since 25 Nov.
6. **Pick a quiet time,** when no clients fill in questionnaires and no consultants
   work (see "Open sessions" below). Ask AHS for a time without testing hours.

## Staging (3 Dec 2026)

Done:

1. **Sheets made from the databases of 3 Dec.** The servers did not have the
   `remap_questionnaire` command yet, so `collect_rows` and `write_mapping_workbook`
   from `sure/remap.py` ran in `manage.py shell` of each `web` container. That step
   only reads codes and counts answers, and the workbook came back base64 over SSH.
   - Prod: the proposal matched the fresh template row for row, nothing was added
     since 25 Nov. `SURE_Remap_2026_prod_2026-12-03.xlsx` is the proposal with the
     current answer counts. It still needs the confirmation of AHS.
   - Staging: `SURE_Remap_2026_staging_2026-12-03.xlsx`, matched to the proposal as
     described in "Before the day", step 5. Decided by hand: "I'm not sure. /
     Questioning" (`SEDFACT-SEXUALITY` 97) → 98, "I had no sex."
     (`SEXHEALTH-PARTNERSGENDER` 99) → 0, "Snorted and injected."
     (`SUBSTANCEUSE-FORM` 3) → 4.
2. **Deploy:** `dev` pushed with the remap (`54b229e1`), `0064_question_archived`
   is applied on staging. Since then reminders, report form gender and the lab
   prefill find no question on staging, until the commit below.
3. **Sheet copied** into the container: `docker compose cp` fails, the containers are
   read-only. The sheet is streamed into the tmpfs `/tmp` instead (see "On the day",
   step 4). It is gone after a restart of the container, so stream it again after
   every deploy.
4. **Dry run** passed: no `WARNING` lines, report in
   `docs/remap-2026/staging-dry-run-2026-12-03.txt` (also
   `/home/debian/sure/staging/remap-dry-run.txt` on the server). The first attempt
   was refused because two options got the same new code, which `apply` does not
   allow.

Done on staging as well:

5. **Commit** on staging at 14:30 UTC (15:30 Swiss time), took 12 seconds:
   ```bash
   ssh debian@100.72.0.35
   cd /home/debian/sure/staging
   docker compose exec -T web python manage.py remap_questionnaire apply /tmp/remap.xlsx --commit \
     | tee remap-commit.txt
   ```
   It ended with `Saved.` and the report is the same as the dry run
   (`docs/remap-2026/staging-commit-2026-12-03.txt`).
6. **Nothing left to recode:** a fresh `template` applied as a dry run changes 0 codes.
   No `SEDFACT-` codes are left, `GENDER` and `SEX` have 1 = Woman/Female and
   2 = Man/Male, `BIRTHYEAR` and `CONSULTANT_reminder` exist in both questionnaires,
   and the archived `PARTNERSGENDER_2026A`, `PRACTICES_2026A` and `SUFORM_2026A` hold
   39, 35 and 32 answers.

Open: the manual checks of "Checks afterwards" on staging (test visit, lab prefill,
report form, reminder, visit export).

If the SSH login fails with "Permission denied (publickey)", the RSA key is not in
the agent: `ssh-add ~/.ssh/id_rsa`.

## On the day

Write down the times, you need them for the checks afterwards.

1. **Backup** the prod database. The compose stack has no database service, so use
   the usual backup of the database behind `DATABASE_URL` in `sure/prod`. Make sure
   it finished and can be read before going on.
2. **Copy the sheet to the server:**
   ```bash
   scp SURE_Remap_2026_confirmed.xlsx debian@100.72.0.35:/home/debian/sure/prod/
   ssh debian@100.72.0.35
   cd /home/debian/sure/prod
   ```
3. **Deploy:** merge into `main`. The GitHub action pulls the images, restarts the
   stack and runs `migrate` (adds the `archived` field, `0064_question_archived`).
   Wait until it finished. **Time T0.**
4. **Dry run** (saves nothing):
   ```bash
   # the container is read-only, /tmp is a tmpfs: stream the file in
   docker compose exec -T web sh -c "cat > /tmp/remap.xlsx" < SURE_Remap_2026_confirmed.xlsx
   docker compose exec -T web python manage.py remap_questionnaire apply /tmp/remap.xlsx \
     | tee remap-dry-run.txt
   ```
   It has to end with `Dry run, nothing was saved.` and must not show `WARNING`
   lines. Compare it with the dry run of the rehearsal. If it fails with
   "The sheet cannot be applied", fix the listed rows (see "Before the day", step 2)
   and run it again.
5. **Commit:**
   ```bash
   docker compose exec -T web python manage.py remap_questionnaire apply /tmp/remap.xlsx --commit \
     | tee remap-commit.txt
   ```
   It ends with `Saved.` **Time T1.** If it fails, the transaction is rolled back
   and nothing changed.
6. **Check that there is nothing left to recode:**
   ```bash
   docker compose exec -T web python manage.py remap_questionnaire template /tmp/after.xlsx
   docker compose exec -T web python manage.py remap_questionnaire apply /tmp/after.xlsx \
     | grep -c -- "->"
   ```
   The count has to be `0`.

## Checks afterwards

In the admin:

- **Questionnaires → Export as Excel** (VCT and Outreach) and compare with the
  codebook: codes, option codes, the three archived `_2026A` questions are not in the
  questionnaire but still exist in the admin.
- **Test visit** at a test location, in VCT and in Outreach:
  - fill in the questionnaire, e.g. gender "Woman" and sex "Female", check in the
    admin that the answers are stored as `1`
  - consultant view: the lab order prefills birth year and gender
  - a report form fills in the gender
  - close the visit with a reminder (e.g. 2 weeks) and check that the reminder is
    scheduled
- **Visit export** for the day of the test visit: columns are called `GENDER_codes`,
  `CONSULTANT_reminder_codes`, …, and the `_2026A` columns are filled for visits
  before June.
- celery and web logs show no errors since T0.

### Open sessions

The browser sends option codes. Someone who opened the questionnaire before T1 and
submits after T1 sends the old codes, which now mean something else (e.g. gender 1
was Man, now Woman). The same goes for consultants with an open visit. Answers
submitted between T0 and T1 are not a problem: they are stored with the old codes
and recoded by the commit, as long as the commit started after them.

List the visits to check by hand, with T1 in Swiss time:

```bash
docker compose exec -T web python manage.py shell -c "
import datetime as dt
from django.utils import timezone
from sure.models import ClientAnswer, ConsultantAnswer
t1 = timezone.make_aware(dt.datetime(2026, 12, 31, 22, 0))  # T1
for model in (ClientAnswer, ConsultantAnswer):
    late = model.objects.filter(
        created_at__gte=t1, created_at__lt=t1 + dt.timedelta(hours=6), visit__created_at__lt=t1
    )
    print(model.__name__, sorted(set(late.values_list('visit__case__id', flat=True))))
"
```

Visits created before T1 with answers after T1 may hold old codes. Check them with
the consultant or the client, or correct them in the admin.

## Rollback

- **Before the commit:** nothing to do. The dry run saves nothing.
- **Commit fails:** the transaction is rolled back, the data is unchanged. The app
  already uses the new names, so fix the sheet and commit soon, or roll back the
  deploy (revert the merge on `main`). Migration `0064` only adds a field and can
  stay.
- **After the commit:** there is no automatic way back. The old codes are not stored
  anywhere else, and merged codes cannot be told apart. Either
  - fix forward with another sheet (`template`, change the codes, `apply`), or
  - restore the backup from step 1 and revert the merge on `main`. This loses
    everything recorded since the backup, so it is only an option shortly after.

## After the switch

- Keep `SURE_Remap_2026_confirmed.xlsx`, `remap-dry-run.txt` and `remap-commit.txt`
  with the project documents. They are the record of which old code became which
  new one.
- Send AHS the points to fix in their codebook (variant columns, formats, the
  duplicate option 0 in `HIVNEG_PROTECTION_2026`, 3_04 used twice, missing Exclusive
  flags, opt-in for centres).
- Fix the typos in the questionnaire texts in the admin ("collegue", "Gender
  idenity"). Text changes are fine, but codes of answered options must not be changed
  in the admin any more: a change of meaning gets a new code.
