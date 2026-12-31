import sys
from pathlib import Path
from django.apps import AppConfig


class AiRecipeAppConfig(AppConfig):
    name = 'ai_recipe_app'

    def ready(self):
        from loguru import logger
        from django.conf import settings

        # Remove Loguru's default stderr handler so we can replace it
        logger.remove()

        # ── Console sink ──────────────────────────────────────────────────────
        logger.add(
            sys.stderr,
            level="DEBUG",
            colorize=True,
            format=(
                "<green>{time:HH:mm:ss}</green> | "
                "<level>{level: <8}</level> | "
                "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> "
                "— <level>{message}</level>"
            ),
        )

        # ── Rotating file sink ────────────────────────────────────────────────
        # Project logs/ normally; /tmp/logs if the project folder is read-only
        for candidate in (Path(settings.BASE_DIR) / "logs", Path("/tmp/logs")):
            try:
                candidate.mkdir(exist_ok=True)
                log_dir = candidate
                break
            except OSError:
                continue
        else:
            log_dir = None

        # Tests don't write to the log files (their deliberate failures would bury real errors), and
        # production keeps INFO and up: DEBUG lines hold whole prompts and replies (chat text, preferences)
        if log_dir and sys.argv[1:2] != ["test"]:
            logger.add(
                log_dir / "recipe_chef_{time:YYYY-MM-DD}.log",
                level="DEBUG" if settings.DEBUG else "INFO",
                rotation="00:00",
                retention="30 days",
                encoding="utf-8",
                format="{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | {name}:{function}:{line} — {message}",
            )

        logger.info("Recipe Chef — app ready, logging initialised")
