"""Entry point for Vercel, gunicorn (app:app) and local development."""
import os

from quizflow import create_app

app = create_app()

if __name__ == "__main__":
    app.run(port=int(os.getenv("PORT", "5001")), debug=os.getenv("FLASK_DEBUG") == "1")
