"""models — extrait de src/app.py (étape 0, refactor P3b). Code déplacé à l'identique."""
from pydantic import BaseModel


class LoginIn(BaseModel):
    username: str
    password: str


class TokenIn(BaseModel):
    name: str = "extension"
    expires_days: int | None = None
    scope: str = "full"  # full | capture (extension : 2 appels seulement)


class PwdIn(BaseModel):
    current: str
    new: str
    wrapped: str = ""  # re-wrap du coffre (comptes protégés) : b64(nonce+ct)
    salt: str = ""     # nouveau sel KDF (comptes protégés)


# ---------------------------------------------------------------- coffre (comptes protégés)
class VaultInitIn(BaseModel):
    salt: str
    wrapped: str
    dek: str


class VaultOpenIn(BaseModel):
    dek: str


# ------------------------------------------------- clé de récupération du coffre
class RecoveryArmIn(BaseModel):
    r_salt: str       # b64 : sel du wrap DEK sous la clé de récupération
    r_auth_salt: str  # b64 : sel de la preuve d'authentification
    r_wrapped: str    # b64(nonce+ct) : DEK chiffrée sous PBKDF2(clé, r_salt)
    r_auth: str       # b64 : PBKDF2(clé, r_auth_salt) — preuve stockée (jamais renvoyée)


class RecoveryStartIn(BaseModel):
    username: str


class RecoveryIn(BaseModel):
    username: str
    proof: str        # b64 : PBKDF2(clé de récupération, r_auth_salt) — authentifie
    dek: str          # b64 : DEK déchiffrée localement avec la clé
    new_password: str
    wrapped: str      # re-wrap de la DEK sous le nouveau mot de passe
    salt: str


# ---------------------------------------------------------------- famille (admin)
class FamilyIn(BaseModel):
    username: str
    display_name: str = ""
    password: str
    mode: str = "standard"  # standard | protected


class FamilyPwdIn(BaseModel):
    password: str


class SettingsIn(BaseModel):
    tax_tmi_lu: float | None = None
    tax_tmi_fr: float | None = None
    tax_married: int | None = None
    tax_av_150k: int | None = None
    tax_substantial: int | None = None
    tax_salary: float | None = None
    tax_salary_withheld: float | None = None
    tax_salary_country: int | None = None
    tax_parts: float | None = None
    tax_lu_class: int | None = None
    tax_rent_real: int | None = None
    fire_return: float | None = None
    fire_inflation: float | None = None
    fire_swr: float | None = None
    fire_birthyear: float | None = None
    cf_loss_1: float | None = None
    cf_loss_2: float | None = None
    cf_loss_3: float | None = None
    cf_loss_4: float | None = None


class AccountIn(BaseModel):
    name: str
    asset_class: str
    institution: str = ""
    currency: str = "EUR"
    cost_basis: float = 0
    fx_override: float | None = None
    open_date: str | None = None
    notes: str = ""
    active: int = 1
    valuation_mode: str = "manual"
    symbol: str = ""
    quantity: float = 0
    initial_value: float | None = None
    fees_pct: float | None = None  # frais de gestion annuels % (v2026.09.025)
    wrapper: str | None = None  # enveloppe fiscale pea|av|cto (v2026.09.027)
    tax_country: str = ""  # pays fiscal fr|lu|'' (v2026.09.031)
    loan_principal: float = 0  # capital restant dû du crédit lié (immo, v2026.09.033)
    loan_rate: float = 0  # taux nominal annuel % du crédit lié (v2026.09.033)
    loan_monthly: float = 0  # mensualité hors assurance du crédit lié (v2026.09.033)
    area_m2: float | None = None  # surface du bien (immo, v2026.09.060)
    price_m2: float | None = None  # prix de référence €/m² du secteur (v2026.09.060)


class PositionIn(BaseModel):
    symbol: str
    label: str = ""
    quantity: float = 0
    pru: float | None = None
    active: int = 1


class DividendIn(BaseModel):
    ex_date: str
    per_share: float
    note: str = ""


class ValIn(BaseModel):
    value: float
    val_date: str | None = None
    note: str = ""


class LoanIn(BaseModel):
    name: str
    loan_type: str = "conso"
    lender: str = ""
    currency: str = "EUR"
    principal_initial: float = 0
    principal_remaining: float = 0
    rate_annual: float = 0
    monthly_payment: float = 0
    insurance_monthly: float = 0
    start_date: str | None = None
    account_id: int | None = None
    notes: str = ""
    active: int = 1


class GoalIn(BaseModel):
    name: str
    kind: str = "custom"
    target_amount: float = 0
    target_date: str | None = None
    scope: str = "all"
    classes: list[str] = []
    account_ids: list[int] = []
    include_debts: int = 0
    family: int = 0
    monthly_contribution: float = 0
    return_pct: float | None = None
    notes: str = ""


class LocContractIn(BaseModel):
    account_id: int | None = None
    tenant: str = ""
    rent_monthly: float = 0
    deposit: float = 0
    start_date: str = ""
    end_date: str | None = None
    active: int = 1
    notes: str = ""


class LocPaymentIn(BaseModel):
    contract_id: int = 0
    op_date: str = ""
    amount: float = 0
    month: str = ""
    cash_account_id: int | None = None
    notes: str = ""


class TcoItemIn(BaseModel):
    kind: str = ""
    label: str = ""
    account_id: int | None = None
    loan_id: int | None = None
    purchase_date: str | None = None
    purchase_price: float | None = None
    resale_value: float | None = None  # valeur résiduelle (argus, v2026.09.060)
    resale_date: str | None = None
    active: int = 1
    notes: str = ""


class TcoImputeIn(BaseModel):
    transaction_id: int = 0
    item_id: int = 0
    category: str = ""


class EncIn(BaseModel):
    password: str
    payload: str = ""


class TxCsvIn(BaseModel):
    account_id: int
    default_kind: str = "deposit"
    csv_text: str


class TxIn(BaseModel):
    account_id: int
    op_date: str
    kind: str
    amount: float
    note: str = ""


# ---------------------------------------------------------------- revenus passifs
class RuleIn(BaseModel):
    account_id: int
    label: str
    amount: float
    freq: str = "monthly"
    months_int: int = 1
    next_date: str
    active: int = 1
    kind: str = "income"  # v2026.09.028 : income | expense (règles de dépenses)


class CfProjectIn(BaseModel):
    platform: str = "bricks"
    name: str = ""
    city: str = ""
    invested: float = 0
    rate: float = 0
    duration_months: int = 0
    start_date: str | None = None
    expected_end_date: str | None = None
    actual_end_date: str | None = None
    status: str = "en_cours"
    repaid_capital: float = 0
    interest_received: float = 0
    interest_net: float = 0
    interest_remaining: float = 0
    interest_remaining_net: float = 0
    real_rate: float = 0
    contract_type: str = ""
    valuation: float = 0
    reinvested_from: int | None = None
    notes: str = ""


class CfPlatformIn(BaseModel):
    platform: str
    balance: float | None = None
    deposited: float | None = None
    invested_value: float | None = None


class CfImportIn(BaseModel):
    b64: str = ""


class CfSyncBodyIn(BaseModel):
    captures: list = []
