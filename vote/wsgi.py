"""Entry point for production servers: gunicorn -b 0.0.0.0:8080 wsgi:app"""
from vote_app import create_app

app = create_app()

if __name__ == "__main__":  # `python wsgi.py` for quick local runs (dev server)
    app.run(host="0.0.0.0", port=app.config["VOTE_CONFIG"].port)
