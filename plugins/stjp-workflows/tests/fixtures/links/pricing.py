"""An existing project file for the link tests: plain functions, written with no knowledge of ProtoGuard."""
import sys

RATES = {"standard": 2.0, "express": 5.0}


def quote(weight, service="standard"):
    print("quoting", weight, service)  # ordinary output must not disturb the reply
    return {"price": weight * RATES[service], "service": service}


def shout(text):
    return str(text).upper()


def deploy(config):
    if config.get("fail"):
        raise RuntimeError("the build broke")
    return {"outcome": config.get("outcome", "Completed"), "version": config.get("version")}


if __name__ == "__main__":
    request = sys.stdin.read()
    if "fail" in request:
        sys.exit("the script failed on purpose")
    print("script saw: " + request)
