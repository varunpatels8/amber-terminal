import os

# textual-serve forces 60 fps; a 0.1 CPU free instance cannot afford that.
os.environ["TEXTUAL_FPS"] = os.environ.get("AMBER_FPS", "15")

from terminal.app import main  # noqa: E402

if __name__ == "__main__":
    main()
