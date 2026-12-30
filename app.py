from webprint import create_app
from webprint.config import HOST, PORT


app = create_app()


if __name__ == "__main__":
    app.run(host=HOST, port=PORT)
