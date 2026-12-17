"""Create the local secret configuration once, without printing its values."""

import os
import secrets
from pathlib import Path


def main():
    path = Path(os.environ.get("CONTAINER_ENV", ".env.container"))
    if path.exists():
        print("Existing configuration preserved: " + str(path))
        return
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as stream:
        for key in ("SECRET_KEY", "POSTGRES_PASSWORD", "APP_DATABASE_PASSWORD"):
            stream.write(key + "=" + secrets.token_hex(32) + "\n")
        stream.write("CONTAINER_BIND=0.0.0.0\nCONTAINER_PORT=8080\nAPP_REVISION=lr4\n")
    print("Created configuration (0600): " + str(path))


if __name__ == "__main__":
    main()
