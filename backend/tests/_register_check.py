import httpx

base = "http://127.0.0.1:8000"
email = "local.user@example.com"
password = "test-pass-123"

with httpx.Client(timeout=30) as client:
    created = client.post(
        f"{base}/auth/register",
        json={
            "name": "Local User",
            "email": email,
            "phone": "9999999999",
            "password": password,
        },
    )
    print("register", created.status_code, created.text)
    created.raise_for_status()
    body = created.json()
    verified = client.post(
        f"{base}/auth/verify-registration",
        json={"registration_id": body["registration_id"], "otp": body["dev_otp"]},
    )
    print("verify", verified.status_code, verified.text)
    verified.raise_for_status()
    logged = client.post(
        f"{base}/auth/login",
        json={"email": email, "password": password},
    )
    print("login", logged.status_code, "token" in logged.json())
    logged.raise_for_status()
    again = client.post(
        f"{base}/auth/register",
        json={
            "name": "Local User",
            "email": email,
            "phone": "9999999999",
            "password": password,
        },
    )
    print("duplicate", again.status_code, again.text)
