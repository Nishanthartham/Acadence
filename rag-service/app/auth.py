from pathlib import Path
import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from .config import settings
from .db import connection

bearer = HTTPBearer(auto_error=False)

def identity(credentials: HTTPAuthorizationCredentials = Depends(bearer)) -> int:
    if not credentials:
        raise HTTPException(401, 'Bearer token required')
    try:
        claims = jwt.decode(credentials.credentials, Path(settings.public_key_path).read_text(),
            algorithms=['RS256'], issuer=settings.issuer, audience=settings.audience,
            options={'require': ['exp', 'nbf', 'sub', 'iss', 'aud']})
        user_id = int(claims['sub'])
        if user_id < 1:
            raise ValueError()
        return user_id
    except (jwt.PyJWTError, ValueError, TypeError):
        raise HTTPException(401, 'Invalid access token') from None

def authorize(conn, user_id, offering):
    row = conn.execute('''SELECT cm.role FROM course_memberships cm JOIN users u USING(user_id)
        WHERE cm.user_id=%s AND cm.offering_id=%s AND u.account_status='ACTIVE'
        AND (NOT EXISTS (SELECT 1 FROM canvas_courses c WHERE c.offering_id=cm.offering_id)
          OR EXISTS (SELECT 1 FROM canvas_enrollments e WHERE e.offering_id=cm.offering_id AND e.owner_id=cm.user_id AND e.active)) ''',
        (user_id, offering)).fetchone()
    if not row:
        raise HTTPException(403, 'Active course membership required')
    return row['role']

def scope(offering: int, user_id: int = Depends(identity)):
    with connection() as conn:
        authorize(conn, user_id, offering)
    return user_id
