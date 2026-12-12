"""errors — extrait de src/app.py (étape 0, refactor P3b). Code déplacé à l'identique."""




class VaultLocked(Exception):
    pass


class TokenScopeDenied(Exception):
    """Jeton API à portée 'capture' utilisé hors de ses deux appels autorisés."""


class ScopeError(Exception):
    """Cible de consultation membre invalide (membre=...)."""

    def __init__(self, detail: str, status: int):
        super().__init__(detail)
        self.detail = detail
        self.status = status
