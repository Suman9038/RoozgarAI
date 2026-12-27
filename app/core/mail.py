from pathlib import Path

from fastapi_mail import ConnectionConfig, FastMail, MessageSchema, MessageType
from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.core.config import settings

TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "templates"

config = ConnectionConfig(
    MAIL_USERNAME=settings.MAIL_USERNAME,
    MAIL_PASSWORD=settings.MAIL_PASSWORD,
    MAIL_FROM=settings.MAIL_FROM,
    MAIL_PORT=settings.MAIL_PORT,
    MAIL_SERVER=settings.MAIL_SERVER,
    MAIL_FROM_NAME=settings.MAIL_FROM_NAME,
    MAIL_STARTTLS=settings.MAIL_STARTTLS,
    MAIL_SSL_TLS=settings.MAIL_SSL_TLS,
    USE_CREDENTIALS=bool(settings.MAIL_USERNAME and settings.MAIL_PASSWORD),
    VALIDATE_CERTS=True,
)

mail = FastMail(config)


class MailService:
    """Handle transactional email rendering and SMTP delivery."""

    env = Environment(
        loader=FileSystemLoader(TEMPLATE_DIR),
        autoescape=select_autoescape(["html", "xml"]),
    )

    @classmethod
    def render_template(cls, template_name: str, context: dict) -> str:
        template = cls.env.get_template(template_name)
        return template.render(**context)

    @staticmethod
    async def send_mail(to_email: str, subject: str, html: str) -> None:
        message = MessageSchema(
            subject=subject,
            recipients=[to_email],
            body=html,
            subtype=MessageType.html,
        )
        await mail.send_message(message)

    @classmethod
    async def send_verification_email(cls, username: str, to_email: str, verification_url: str) -> None:
        html = cls.render_template(
            "verify_email.html",
            {"username": username, "verification_url": verification_url},
        )
        await cls.send_mail(to_email=to_email, subject="Verify Your Email - Roozgar AI", html=html)

    @classmethod
    async def send_welcome_email(cls, username: str, to_email: str) -> None:
        html = cls.render_template("welcome.html", {"username": username})
        await cls.send_mail(to_email=to_email, subject="Welcome to Roozgar AI", html=html)

    @classmethod
    async def send_password_reset_email(cls, username: str, to_email: str, reset_url: str) -> None:
        html = cls.render_template(
            "password_reset.html",
            {"username": username, "reset_url": reset_url},
        )
        await cls.send_mail(to_email=to_email, subject="Reset Your Password - Roozgar AI", html=html)
