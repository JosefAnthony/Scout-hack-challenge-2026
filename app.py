import logging

from flask import Flask, render_template
from flask_cors import CORS

from database.db import ensure_schema
from routes.tasks import task_routes

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)

app = Flask(__name__)
CORS(app)

ensure_schema()

app.register_blueprint(task_routes, url_prefix="/api/tasks")


@app.route("/")
def home():
    return render_template("index.html")


@app.route("/campaigns")
def campaigns():
    return render_template("campaigns.html")


if __name__ == "__main__":
    app.run(debug=True, port=5000)
