"""Ошибки, на которые рантайм реагирует по-разному."""


class NotifierError(Exception):
    """Базовая ошибка бота."""


class ConfigError(NotifierError):
    """Некорректная или неполная конфигурация — чинится только руками."""


class ManualInterventionRequired(NotifierError):
    """Okta требует участия человека: MFA, капча, смена пароля.

    Обходить такое автоматически нельзя и не нужно: рантайм останавливается,
    шлёт сигнал в Telegram и ждёт ручного релогина (`python -m navisphere login`).
    """


class SessionExpired(NotifierError):
    """Сохранённая сессия больше не валидна — нужен повторный логин."""


class SignInNeeded(SessionExpired):
    """Сайт ждёт входа человека: свежий токен взять неоткуда, повторять сразу незачем."""


class FetchError(NotifierError):
    """Разовый сбой при получении списка грузов (сеть, 5xx, таймаут)."""


class RateLimited(FetchError):
    """Сайт просит реже (429) или перегружен (5xx): биржа ненадолго отдыхает."""

    def __init__(self, message: str = "", *, status: int = 429) -> None:
        super().__init__(message)
        self.status = status


class BrowserUnavailable(FetchError):
    """Chrome с отладочным портом не отвечает: закрыт или ещё не открыт.

    Это не повод останавливать бота: Chrome можно открыть снова.
    """


class BrowserStuck(FetchError):
    """Chrome отвечает, но подключение к его вкладкам виснет — какая-то вкладка зависла."""


class TelegramError(NotifierError):
    """Telegram Bot API отказал: неверный токен, чужой chat_id, недоступный сервис."""
