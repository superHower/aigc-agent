"""Registration awards share the account-creation transaction."""
def amount(db):
    row = db.execute("SELECT value FROM system_settings WHERE key='registration_credits'").fetchone()
    return int(row['value']) if row else 500


def award(db, user_id):
    from backend.services import credits
    credits.ensure_account(db, user_id)
    value = amount(db)
    if value:
        credits.grant(db, user_id, value, 'trial', 'registration:' + user_id)
