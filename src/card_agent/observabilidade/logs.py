"""Configuração de logs estruturados em JSON."""

import logging

import structlog


def configurar_logs(nivel: str = "INFO") -> None:
    """Configura o structlog para emitir JSON, incluindo variáveis de contexto."""
    nivel_numerico = logging.getLevelNamesMapping().get(nivel.upper(), logging.INFO)
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(ensure_ascii=False),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(nivel_numerico),
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=False,
    )
