import sys

from . import config


def _doctor() -> int:
    """Smoke run for the release bundle: imports every dependency the service needs and checks FFmpeg.
    Exit 0 only when the service could start. Prints no book text and no secret."""
    import shutil
    import fastapi, httpx, sqlalchemy, uvicorn  # noqa: F401 - the frozen build must carry them
    from . import app as _app, ui  # noqa: F401
    s = config.load()
    print(f"data_dir={s.data_dir}")
    print(f"host_url={'set' if s.host_url else 'unset'}")
    missing = [t for t in ("/usr/bin/ffmpeg", "/usr/bin/ffprobe") if not shutil.which(t)]
    for tool in ("/usr/bin/ffmpeg", "/usr/bin/ffprobe"):
        print(tool, "missing" if tool in missing else "ok")
    if ui.build_page() is None:
        print("frontend: missing")
        return 1
    return 1 if missing else 0


def main(argv):
    cmd = argv[0] if argv else "serve"
    if cmd == "serve":
        import uvicorn
        from .app import create_app
        s = config.load()
        uvicorn.run(create_app(s), host=config.HOST, port=config.port(), log_level="info")
    elif cmd == "doctor":
        sys.exit(_doctor())
    elif cmd == "provision":
        # Nothing to download: TaleForge carries no model. Only prepares its private data directory.
        s = config.load()
        s.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        print("provisioned")
    else:
        sys.exit("usage: tf.sh serve|doctor|provision")


if __name__ == "__main__":
    main(sys.argv[1:])
