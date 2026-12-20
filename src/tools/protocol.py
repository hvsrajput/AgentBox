import json


def encode(request_id, name, payload):
    return json.dumps(dict(version=1, request_id=request_id, tool=name, args=payload)).encode()


def decode(data, request_id, limit):
    value = json.loads(data)
    keys = {"version", "request_id", "output", "exit_code", "truncated", "success", "error_type"}
    if not isinstance(value, dict) or set(value) != keys:
        raise ValueError("invalid response fields")
    code, ok, error = value["exit_code"], value["success"], value["error_type"]
    if (type(value["version"]) is not int or value["version"] != 1
            or value["request_id"] != request_id or type(ok) is not bool
            or type(value["truncated"]) is not bool or not isinstance(value["output"], str)
            or len(value["output"].encode()) > limit + 256
            or (code is not None and type(code) is not int)
            or (ok and (error is not None or value["truncated"] or code not in (None, 0)))
            or (not ok and (not isinstance(error, str) or not error or code == 0))):
        raise ValueError("invalid response values")
    return value
