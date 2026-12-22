# QuizFlow

Timed quizzes for classrooms. A teacher writes a quiz and shares its code; students join with the code, their name and an email address; multiple choice is marked on submission.

Python (Flask) and PostgreSQL, with plain HTML, CSS and JavaScript. No build step.

## What it does

- **Students** join with a code. Answers save as they work, the clock runs on the server, and each email address gets one attempt per quiz. Results can be printed or saved as a PDF.
- **Teachers** write multiple-choice and written questions, open and close quizzes, mark written answers and download results as a CSV. They see only their own quizzes, and their plan limits how many they can create.
- **The admin** sees every quiz and result, checks bKash, Nagad and Upay payments, and manages teacher accounts. Approving a payment creates or renews the teacher's account and shows them their login details straight away.

## Run it locally

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env      # then fill in the values
python app.py             # http://localhost:5001, admin at /admin
```

For a quick look without PostgreSQL, set `DATABASE_URL=sqlite:////tmp/quizflow.db`.

## Deploy to Vercel

1. Import the repository.
2. Under **Settings → Environment Variables**, set `DATABASE_URL` and `ADMIN_PASSWORD`. If you do not set `SECRET_KEY`, a random one is created and kept in the database. `.env.example` lists the optional ones, including email.
3. Redeploy, then open `/api/health`. It should say `ok`. `not configured` comes with the names of the variables to fix; `ADMIN_PASSWORD` is also listed if it is too common.

Tables are created on the first API request. An older QuizFlow database is upgraded in place: missing columns are added and nothing is removed.

On any other host, run `gunicorn app:app` and set `TRUST_PROXY=true` if it sits behind a reverse proxy.

## Tests

```bash
pytest
TEST_DATABASE_URL=postgresql://localhost/quizflow_test pytest   # wipes that database
```

## Layout

| Path | Contents |
| --- | --- |
| `app.py` | Entry point |
| `quizflow/student.py` | Joining, taking and submitting a quiz |
| `quizflow/studio.py` | Staff sign-in, quiz editing, results |
| `quizflow/billing.py` | Plans, payments, teacher accounts |
| `quizflow/schema.py` | Table creation and upgrades |
| `templates/`, `static/` | Pages, styles, scripts, fonts |

## Known limits

- Student email addresses are not verified, so someone who knows the code can sit a quiz under another person's address. Results stay private to the browser that took the quiz.
- Payments are checked by hand. There is no bKash, Nagad or Upay API integration.

## License

MIT. See `LICENSE`. The Montserrat and Anek Bangla fonts are under the SIL Open Font License.
