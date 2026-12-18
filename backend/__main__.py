import sys

from . import config


def main(argv):
    cmd = argv[0] if argv else "serve"
    if cmd == "serve":
        import uvicorn
        from .app import create_app
        s = config.load()
        uvicorn.run(create_app(s), host=config.HOST, port=config.port(), log_level="info")
    elif cmd == "doctor":
        import shutil
        s = config.load()
        print(f"data_dir={s.data_dir}")
        for tool in ("/usr/bin/ffmpeg", "/usr/bin/ffprobe"):
            print(tool, "ok" if shutil.which(tool) else "missing")
    else:
        sys.exit("usage: tf.sh serve|doctor")


if __name__ == "__main__":
    main(sys.argv[1:])
