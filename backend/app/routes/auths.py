from fastapi import APIRouter, HTTPException
from app.schemas.auth import RegisterRequest, VerifyRegistrationRequest ,ResendOTPRequest, LoginRequest
from app.db.database import get_connection
from app.core.security import create_token, hash_password, verify_password
from app.core.mail import conf, mail_is_configured
from app.db.database import as_datetime
from fastapi_mail import FastMail, MessageSchema, MessageType
from datetime import datetime, timedelta, timezone
import psycopg
import random
import sqlite3

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post("/register")
async def register(data: RegisterRequest):
    email = data.email.strip().lower()
    phone = data.phone.strip()

    if not phone:
        raise HTTPException(
            status_code=400,
            detail="Phone number is required"
        )

    conn = get_connection()

    try:
        with conn.cursor() as cur:
            _ensure_unique_user(cur, email, phone)

            otp = str(random.randint(100000, 999999))

            otp_hash = hash_password(otp)

            password_hash = hash_password(data.password)

            expires_at = datetime.now(timezone.utc) + timedelta(minutes=10)

            cur.execute(
                """
                INSERT INTO pending_registrations
                (name, email, password_hash, phone, otp_hash, expires_at)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    data.name.strip(),
                    email,
                    password_hash,
                    phone,
                    otp_hash,
                    expires_at
                )
            )

            registration_id = cur.fetchone()[0]

        conn.commit()

        message = MessageSchema(
            subject="Nyaay Sakha - Email Verification",
            recipients=[email],
            body=f"""
            <html>
                <body>
                    <h2>Nyaay Sakha</h2>

                    <p>Your verification OTP is:</p>

                    <h1>{otp}</h1>

                    <p>This OTP is valid for 10 minutes.</p>

                    <p>If you did not request this registration, please ignore this email.</p>
                </body>
            </html>
            """,
            subtype=MessageType.html
        )

        dev_otp = await _send_otp(message, otp)

        payload = {
            "message": "Registration created. OTP verification required.",
            "registration_id": str(registration_id),
        }
        if dev_otp:
            payload["dev_otp"] = dev_otp
            payload["message"] = "Registration created. Email is not configured, so the code is shown on the next screen."
        return payload

    finally:
        conn.close()

@router.post("/verify-registration")
def verify_registration(data: VerifyRegistrationRequest):

    conn = get_connection()

    try:
        with conn.cursor() as cur:

            cur.execute(
                """
                SELECT id, name, email, password_hash, phone,
                       otp_hash, expires_at
                FROM pending_registrations
                WHERE id = %s
                """,
                (data.registration_id,)
            )

            registration = cur.fetchone()

            if not registration:
                raise HTTPException(
                    status_code=404,
                    detail="Registration not found"
                )

            (
                registration_id,
                name,
                email,
                password_hash,
                phone,
                otp_hash,
                expires_at
            ) = registration

            if datetime.now(timezone.utc) > as_datetime(expires_at):
                raise HTTPException(
                    status_code=400,
                    detail="OTP expired"
                )

            if not verify_password(data.otp, otp_hash):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid OTP"
                )

            _ensure_unique_user(cur, email, phone)

            try:
                cur.execute(
                    """
                    INSERT INTO users
                    (name, email, password_hash, phone, email_verified)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (
                        name,
                        email,
                        password_hash,
                        phone,
                        True
                    )
                )
            except (psycopg.errors.UniqueViolation, sqlite3.IntegrityError) as exc:
                conn.rollback()
                _raise_unique_user_error(exc)

            cur.execute(
                """
                DELETE FROM pending_registrations
                WHERE id = %s
                """,
                (registration_id,)
            )

        conn.commit()

        return {
            "message": "Registration successful"
        }

    finally:
        conn.close()

@router.post("/resend-otp")
async def resend_otp(data: ResendOTPRequest):

    conn = get_connection()

    try:
        with conn.cursor() as cur:

            cur.execute(
                """
                SELECT id, email
                FROM pending_registrations
                WHERE id = %s
                """,
                (data.registration_id,)
            )

            registration = cur.fetchone()

            if not registration:
                raise HTTPException(
                    status_code=404,
                    detail="Registration not found"
                )

            registration_id, email = registration

            otp = str(random.randint(100000, 999999))

            otp_hash = hash_password(otp)

            expires_at = datetime.now(timezone.utc) + timedelta(minutes=10)

            cur.execute(
                """
                UPDATE pending_registrations
                SET otp_hash = %s,
                    expires_at = %s
                WHERE id = %s
                """,
                (
                    otp_hash,
                    expires_at,
                    registration_id
                )
            )

        conn.commit()

        message = MessageSchema(
            subject="Nyaay Sakha - New Verification OTP",
            recipients=[email],
            body=f"""
            <html>
                <body>
                    <h2>Nyaay Sakha</h2>

                    <p>Your new verification OTP is:</p>

                    <h1>{otp}</h1>

                    <p>This OTP is valid for 10 minutes.</p>

                    <p>Your previous OTP is no longer valid.</p>
                </body>
            </html>
            """,
            subtype=MessageType.html
        )

        dev_otp = await _send_otp(message, otp)

        payload = {"message": "New OTP sent successfully"}
        if dev_otp:
            payload["dev_otp"] = dev_otp
            payload["message"] = "Email is not configured. Use the code shown on this page."
        return payload

    finally:
        conn.close()


@router.post("/login")
def login(data: LoginRequest):
    conn=get_connection()

    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, password_hash FROM users WHERE email = %s",
                (data.email.lower(),)
            )

            user = cur.fetchone()

            if not user:
                raise HTTPException(
                    status_code=404,
                    detail="User not found"
                )

            user_id, password_hash = user

            if not verify_password(data.password, password_hash):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid credentials"
                )

        token = create_token(user_id)

        return {
            "message": "Login successful",
            "token": token
        }
    finally:
        conn.close()


def _ensure_unique_user(cur, email, phone):
    """Ensure neither email nor phone is already registered in users."""
    if phone:
        cur.execute(
            "SELECT email, phone FROM users WHERE email = %s OR phone = %s",
            (email, phone),
        )
    else:
        cur.execute(
            "SELECT email, phone FROM users WHERE email = %s",
            (email,),
        )

    existing = cur.fetchone()
    if not existing:
        return

    existing_email, _ = existing
    if (existing_email or "").lower() == email.lower():
        raise HTTPException(
            status_code=400,
            detail="Email already registered",
        )
    raise HTTPException(
        status_code=400,
        detail="Phone number already registered",
    )


def _raise_unique_user_error(exc):
    message = str(exc).lower()
    if "phone" in message:
        raise HTTPException(
            status_code=400,
            detail="Phone number already registered",
        )
    raise HTTPException(
        status_code=400,
        detail="Email already registered",
    )


async def _send_otp(message, otp):
    if not mail_is_configured():
        return otp

    try:
        await FastMail(conf).send_message(message)
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail="The verification email could not be sent. Please try again in a moment."
        ) from exc
    return None