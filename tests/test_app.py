from datetime import timedelta

import pytest
from sqlalchemy import create_engine, text

from quizflow import OLD_URLS, create_app
from quizflow.models import Attempt, Question, Quiz, Teacher, db, utcnow


def mc(text="2+2?", correct=1):
    return {"type": "multiple_choice", "text": text, "options": ["3", "4", "5", ""], "correct": correct}


WRITTEN = {"type": "written", "text": "ব্যাখ্যা করুন", "sampleAnswer": "কারণ", "maxWords": 100}


def make_quiz(staff, open_it=True, **over):
    data = {"title": "Maths", "minutes": 10, "passMark": 50, "code": "ABCD12", "questions": [mc(), mc("1+2?", 0)]}
    quiz = staff("POST", "/studio/quizzes", **{**data, **over})["quiz"]
    if open_it:
        staff("POST", f"/studio/quizzes/{quiz['id']}/open", open=True)
    return quiz


def join(b, email="a@b.co", code="abcd12", **kw):
    return b("POST", "/join", code=code, name="Asha", email=email, **kw)


def answers_for(paper, *values):
    return {str(q["id"]): v for q, v in zip(paper["questions"], values)}


def test_student_is_marked_by_the_server(admin, browser):
    make_quiz(admin)
    s = browser()
    join(s)
    assert s("GET", "/quiz")["state"] == "ready"
    paper = s("POST", "/quiz/start")
    assert "correct" not in str(paper).lower()
    result = s("POST", "/quiz/submit", answers=answers_for(paper, 1, 2))["result"]
    assert (result["score"], result["total"], result["percentage"]) == (1, 2, 50)
    assert result["details"][1]["answer"] == "3"
    again = s("POST", "/quiz/submit", answers=answers_for(paper, 1, 0))["result"]
    assert again["score"] == 1
    assert len(admin("GET", "/studio/results")["results"]) == 1


def test_second_attempt_is_refused_and_result_stays_private(admin, browser):
    make_quiz(admin)
    s = browser()
    join(s)
    s("POST", "/quiz/submit", answers={}, expect=409)
    s("POST", "/quiz/start")
    s("POST", "/quiz/submit", answers={})
    assert join(s)["next"] == "result"
    other = browser()
    join(other, email="A@B.co", expect=409)
    other("GET", "/quiz", expect=401)


def test_same_student_can_take_a_different_quiz(admin, browser):
    make_quiz(admin)
    make_quiz(admin, code="WXYZ99")
    s = browser()
    for code in ("ABCD12", "WXYZ99"):
        join(s, code=code)
        s("POST", "/quiz/start")
        s("POST", "/quiz/submit", answers={})
    assert len(admin("GET", "/studio/results")["results"]) == 2


def test_answers_save_and_late_answers_are_ignored(app, admin, browser):
    make_quiz(admin)
    s = browser()
    join(s)
    paper = s("POST", "/quiz/start")
    s("PUT", "/quiz/answers", answers=answers_for(paper, 1))
    assert s("GET", "/quiz")["answers"] == answers_for(paper, 1)
    with app.app_context():
        Attempt.query.update({"deadline": utcnow() - timedelta(minutes=1)})
        db.session.commit()
    s("PUT", "/quiz/answers", answers=answers_for(paper, 1, 0), expect=409)
    assert s("POST", "/quiz/submit", answers=answers_for(paper, 1, 0))["result"]["score"] == 1


def test_bad_answers_do_not_crash_marking(admin, browser):
    make_quiz(admin)
    s = browser()
    join(s)
    paper = s("POST", "/quiz/start")
    s("POST", "/quiz/submit", answers=[1], expect=400)
    assert s("POST", "/quiz/submit", answers=answers_for(paper, 99, True))["result"]["score"] == 0


def test_closed_and_unknown_codes_are_refused_then_limited(admin, browser):
    make_quiz(admin, open_it=False)
    s = browser()
    join(s, expect=404)
    for _ in range(39):
        join(s, code="NOPE99", expect=404)
    join(s, code="NOPE99", expect=429)


def test_written_answers_are_marked_by_hand(admin, browser):
    make_quiz(admin, questions=[mc(), WRITTEN], showAnswers=False)
    s = browser()
    join(s)
    paper = s("POST", "/quiz/start")
    result = s("POST", "/quiz/submit", answers=answers_for(paper, 1, "আমার উত্তর"))["result"]
    assert (result["score"], result["pending"]) == (1, 1)
    assert "answer" not in result["details"][0]
    rid = admin("GET", "/studio/results")["results"][0]["id"]
    admin("POST", f"/studio/results/{rid}/mark", index=0, correct=True, expect=400)
    marked = admin("POST", f"/studio/results/{rid}/mark", index=1, correct=True)
    assert (marked["score"], marked["pending"], marked["percentage"]) == (2, 0, 100)


def test_staff_endpoints_need_a_session(app, browser):
    b = browser()
    checked = 0
    for rule in app.url_map.iter_rules():
        if rule.rule.startswith("/api/studio"):
            path = rule.rule.replace("<int:quiz_id>", "1").replace("<int:submission_id>", "1") \
                .replace("<int:payment_id>", "1").replace("<int:teacher_id>", "1")
            for method in rule.methods - {"HEAD", "OPTIONS"}:
                b(method, path[4:], expect=401)
                checked += 1
    assert checked >= 15


def test_login_is_limited_and_csrf_header_required(app, browser):
    b = browser()
    assert app.test_client().post("/api/staff/login", json={}).status_code == 403
    for _ in range(10):
        b("POST", "/staff/login", username="admin", password="wrong", expect=401)
    b("POST", "/staff/login", username="admin", password="correct-horse", expect=429)


@pytest.mark.parametrize("bad", [
    {"title": ""}, {"minutes": 0}, {"minutes": "10"}, {"code": "a b"}, {"questions": [mc(correct=3)]},
    {"questions": [mc(correct=None)]}, {"questions": [{**mc(), "options": ["1", "", "3"]}]},
    {"questions": [{**mc(), "options": ["1", "1"]}]}, {"questions": "x"}])
def test_invalid_quizzes_are_rejected(admin, bad):
    admin("POST", "/studio/quizzes", expect=400, **{"title": "T", "questions": [mc()], **bad})


def test_editing_keeps_order_and_ids(admin):
    quiz = make_quiz(admin)
    path = f"/studio/quizzes/{quiz['id']}"
    admin("PUT", path, expect=409, **quiz)
    admin("POST", path + "/open", open=False)
    q1, q2 = quiz["questions"]
    saved = admin("PUT", path, **{**quiz, "questions": [q2, WRITTEN, q1]})["quiz"]["questions"]
    assert [saved[0]["id"], saved[2]["id"]] == [q2["id"], q1["id"]]
    assert saved[1]["type"] == "written"
    saved = admin("PUT", path, **{**quiz, "questions": [q1]})["quiz"]
    assert len(saved["questions"]) == 1
    make_quiz_clash = {"title": "x", "code": "abcd12", "questions": []}
    admin("POST", "/studio/quizzes", expect=409, **make_quiz_clash)


def test_deleting_a_quiz_keeps_results_and_csv_is_safe(admin, browser):
    quiz = make_quiz(admin)
    s = browser()
    s("POST", "/join", code="ABCD12", name="=HYPERLINK(1)", email="x@y.co")
    s("POST", "/quiz/start")
    s("POST", "/quiz/submit", answers={})
    admin("DELETE", f"/studio/quizzes/{quiz['id']}")
    assert admin("GET", "/studio/results")["results"][0]["quiz"] == "Maths"
    csv = admin.client.get("/api/studio/results.csv").get_data(as_text=True)
    assert "'=HYPERLINK" in csv and "Maths" in csv


def send_payment(browser, expect=200, **over):
    data = {"plan": "Basic", "email": "t@school.edu", "method": "BKASH", "sender": "01712 345678", "trxId": "TRX12345"}
    return browser()("POST", "/payments", expect=expect, **{**data, **over}).get("token")


def pay(browser, admin, trx="TRX12345", plan="Basic"):
    token = send_payment(browser, trxId=trx, plan=plan)
    pid = admin("GET", "/studio/payments")["payments"][0]["id"]
    return pid, admin("POST", f"/studio/payments/{pid}/approve"), token


@pytest.mark.parametrize("bad", [{"plan": "Free"}, {"method": "CASH"}, {"sender": "0123"}, {"trxId": "ab-c"},
                                 {"email": "nope"}, {"trxId": ""}])
def test_bad_payment_details_are_refused(browser, bad):
    send_payment(browser, expect=400, **bad)


def test_login_details_appear_when_the_payment_is_received(admin, browser):
    token = send_payment(browser, trxId="9ab3 cd45ef", method="NAGAD", sender="+8801712345678")
    b = browser()
    status = lambda t=token: b("POST", "/payments/status", token=t)
    assert status()["status"] == "pending" and "password" not in status()
    b("POST", "/payments/status", token="guess", expect=404)
    row = admin("GET", "/studio/payments")["payments"][0]
    assert (row["trxId"], row["method"], row["sender"]) == ("9AB3CD45EF", "Nagad", "01712345678")
    assert admin("GET", "/staff/me")["me"]["pendingPayments"] == 1
    approved = admin("POST", f"/studio/payments/{row['id']}/approve")
    assert status()["password"] == approved["password"]
    b("POST", "/staff/login", username="t@school.edu", password=status()["password"])
    # A stranger who pays for someone else's address must not learn their password.
    _, _, second = pay(browser, admin, trx="OTHER123")
    assert status(second)["status"] == "approved" and "password" not in status(second)
    b("POST", "/staff/password", current=approved["password"], new="a-new-password")
    assert "password" not in status()


def test_payment_not_received_can_be_sent_again(admin, browser):
    token = send_payment(browser)
    send_payment(browser, expect=409)
    pid = admin("GET", "/studio/payments")["payments"][0]["id"]
    admin("POST", f"/studio/payments/{pid}/reject")
    seen = browser()("POST", "/payments/status", token=token)
    assert seen["status"] == "rejected" and "could not find" in seen["reason"]
    again = send_payment(browser, plan="Premium")
    assert browser()("POST", "/payments/status", token=again)["plan"] == "Premium"
    browser()("POST", "/payments/status", token=token, expect=404)
    assert len(admin("GET", "/studio/payments")["payments"]) == 1


def test_payment_to_teacher_account(app, admin, browser):
    pid, account, _ = pay(browser, admin)
    admin("POST", f"/studio/payments/{pid}/approve", expect=409)
    send_payment(browser, trxId="trx12345", expect=409)

    t = browser()
    me = t("POST", "/staff/login", username="T@school.edu", password=account["password"])["me"]
    assert me["mustChangePassword"] and me["plan"]["limit"] == 10
    t("GET", "/studio/payments", expect=403)
    t("POST", "/staff/password", current="nope", new="a-new-password", expect=403)
    t("POST", "/staff/password", current=account["password"], new="a-new-password")
    assert t("GET", "/staff/me")["me"]["mustChangePassword"] is False

    theirs = make_quiz(admin)
    t("GET", f"/studio/quizzes/{theirs['id']}", expect=404)
    t("DELETE", f"/studio/quizzes/{theirs['id']}", expect=404)
    make_quiz(t, code="TEACH1")
    assert [q["code"] for q in t("GET", "/studio/quizzes")["quizzes"]] == ["TEACH1"]

    with app.app_context():
        Teacher.query.update({"quizzes_used": 10})
        db.session.commit()
    t("POST", "/studio/quizzes", title="More", questions=[mc()], expect=403)
    assert pay(browser, admin, trx="TRX99999", plan="Premium")[1]["password"] is None
    make_quiz(t, code="TEACH2")
    with app.app_context():
        assert Teacher.query.one().expires_at > utcnow() + timedelta(days=59)
        Teacher.query.update({"expires_at": utcnow() - timedelta(days=1)})
        db.session.commit()
        tid = Teacher.query.one().id
    t("POST", "/studio/quizzes", title="More", questions=[mc()], expect=403)
    admin("POST", f"/studio/teachers/{tid}/active", active=False)
    t("GET", "/staff/me", expect=401)


def test_teacher_only_sees_own_results(admin, browser):
    _, account, _ = pay(browser, admin)
    t = browser()
    t("POST", "/staff/login", username="t@school.edu", password=account["password"])
    make_quiz(admin)
    s = browser()
    join(s)
    s("POST", "/quiz/start")
    s("POST", "/quiz/submit", answers={})
    rid = admin("GET", "/studio/results")["results"][0]["id"]
    assert t("GET", "/studio/results")["results"] == []
    t("GET", f"/studio/results/{rid}", expect=404)
    t("POST", f"/studio/results/{rid}/mark", index=0, correct=True, expect=404)
    assert "Asha" not in t.client.get("/api/studio/results.csv").get_data(as_text=True)


def test_pages_old_links_and_private_files(app):
    c = app.test_client()
    for path in ("/", "/join", "/quiz", "/admin", "/pricing", "/pay?plan=Premium", "/pay/status"):
        r = c.get(path)
        assert r.status_code == 200 and "js/common.js?v=" in r.text
        assert "default-src 'self'" in r.headers["Content-Security-Policy"]
    for old, new in OLD_URLS.items():
        assert c.get(old).headers["Location"] == new
    for path in ("/app.py", "/.env", "/instance/quizflow.db", "/static/../app.py", "/api/nope"):
        assert c.get(path).status_code == 404
    assert c.get("/api/health").get_json() == {"status": "ok"}


@pytest.mark.parametrize("settings", [{}, {"DATABASE_URL": "sqlite://", "SECRET_KEY": "x", "ADMIN_PASSWORD": "admin123"}])
def test_unconfigured_site_shows_pages_but_no_api(settings):
    base = {"DATABASE_URL": "", "SECRET_KEY": "", "ADMIN_PASSWORD": ""}
    c = create_app({**base, **settings}).test_client()
    assert c.get("/").status_code == 200
    health = c.get("/api/health")
    assert health.status_code == 503 and "ADMIN_PASSWORD" in health.get_json()["missing"]
    r = c.post("/api/staff/login", json={"username": "admin", "password": "admin123"}, headers={"X-QuizFlow": "1"})
    assert r.status_code == 503


def test_signing_key_is_created_once_and_shared(app, db_url):
    settings = {"DATABASE_URL": db_url, "SECRET_KEY": "", "ADMIN_PASSWORD": "correct-horse"}
    one, two = create_app(settings), create_app(settings)
    c = one.test_client()
    headers = {"X-QuizFlow": "1"}
    r = c.post("/api/staff/login", json={"username": "admin", "password": "correct-horse"}, headers=headers)
    assert r.status_code == 200
    other = two.test_client()
    other.set_cookie("session", c.get_cookie("session").value)
    assert other.get("/api/staff/me").status_code == 200
    assert one.secret_key == two.secret_key and len(one.secret_key) == 64
    for a in (one, two):
        with a.app_context():
            db.session.remove()
            db.engine.dispose()


def test_unreachable_database_gives_a_clear_error(tmp_path):
    c = create_app({"DATABASE_URL": f"sqlite:///{tmp_path}/no/such/dir.db", "SECRET_KEY": "",
                    "ADMIN_PASSWORD": "correct-horse"}).test_client()
    assert c.get("/api/staff/me").status_code == 503


LEGACY = """
CREATE TABLE users (id {pk}, name VARCHAR(255) NOT NULL, email VARCHAR(255) UNIQUE NOT NULL, password VARCHAR(255) NOT NULL, created_at TIMESTAMP);
CREATE TABLE quizzes (id {pk}, title VARCHAR(255) NOT NULL, description TEXT, time_limit INTEGER, is_active BOOLEAN, quiz_access_code VARCHAR(20) UNIQUE, created_at TIMESTAMP);
CREATE TABLE questions (id {pk}, quiz_id INTEGER REFERENCES quizzes(id), question_text TEXT NOT NULL, question_type VARCHAR(50), options JSON, correct_answer TEXT NOT NULL);
CREATE TABLE submissions (id {pk}, submission_id VARCHAR(36) UNIQUE NOT NULL, user_id INTEGER REFERENCES users(id), score INTEGER, total_questions INTEGER, percentage FLOAT, feedback TEXT, submitted_at TIMESTAMP, detailed_results JSON, access_code VARCHAR(5));
INSERT INTO users (name, email, password) VALUES ('Old', 'Old@School.edu', '12345');
INSERT INTO quizzes (title, time_limit, is_active, quiz_access_code) VALUES ('Old quiz', 60, true, '48291');
INSERT INTO questions (quiz_id, question_text, question_type, options, correct_answer) VALUES (1, '2+2?', 'multiple_choice', '["3","4","5","6"]', '4');
INSERT INTO questions (quiz_id, question_text, question_type, options, correct_answer) VALUES (1, 'Why?', 'written', '[]', 'Because');
INSERT INTO submissions (submission_id, user_id, score, total_questions, percentage, access_code) VALUES ('old-1', 1, 1, 2, 50, '48291')
"""


def test_old_database_is_upgraded_in_place(db_url, app, admin_after_legacy):
    admin, browser = admin_after_legacy
    quiz = admin("GET", "/studio/quizzes")["quizzes"][0]
    assert (quiz["minutes"], quiz["submissionCount"]) == (60, 1)
    assert admin("GET", "/studio/results")["results"][0]["quiz"] == "Old quiz"
    join(browser(), email="old@school.edu", code="48291", expect=409)
    s = browser()
    join(s, code="48291")
    paper = s("POST", "/quiz/start")
    assert s("POST", "/quiz/submit", answers=answers_for(paper, 1, "x"))["result"]["score"] == 1


@pytest.fixture
def admin_after_legacy(db_url, app, browser):
    engine = create_engine(db_url)
    pk = "SERIAL PRIMARY KEY" if engine.dialect.name == "postgresql" else "INTEGER PRIMARY KEY"
    with engine.begin() as conn:
        for statement in LEGACY.format(pk=pk).strip().split(";\n"):
            conn.execute(text(statement.replace(":", "\\:")))
    engine.dispose()
    b = browser()
    b("POST", "/staff/login", username="admin", password="correct-horse")
    return b, browser


@pytest.mark.parametrize("stored,index", [("1", 1), ("B", 1), ("Yes", 0), ("9", None)])
def test_correct_answer_formats(stored, index):
    assert Question(option_a="Yes", option_b="No", correct_answer=stored).correct_index == index


def test_old_time_limits():
    assert Quiz(time_limit=1200).minutes == 20 and Quiz(time_limit=45).minutes == 45
