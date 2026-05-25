from flask import Flask, render_template
from flask_cors import CORS
from routes.tasks import task_routes

app = Flask(__name__)
CORS(app)

app.register_blueprint(task_routes, url_prefix="/api/tasks")

@app.route("/")
def home():
    return render_template("index.html")

if __name__ == "__main__":
    app.run(debug=True, port=5000)