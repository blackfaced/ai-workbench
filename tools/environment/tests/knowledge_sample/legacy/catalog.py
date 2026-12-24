"""Local test gateway. The store returns (owner, title) pairs."""


def identity(session):
    if session != "valid":
        raise PermissionError
    return "reader"


def lookup(owner, key, store):
    account, title = store(key)
    if account != owner:
        raise PermissionError
    return title


def request(session, key, store, events):
    try:
        owner = identity(session)
        return 200, lookup(owner, key, store)
    except PermissionError:
        events.append("denied")
        return 403, "denied"
    except Exception:
        events.append("failed")
        return 500, "failed"


def display(response):
    status, message = response
    return message if status == 200 else f"Error: {message}"
