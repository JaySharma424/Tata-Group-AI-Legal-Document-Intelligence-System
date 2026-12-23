import os
import secrets
from datetime import datetime, timedelta
from typing import Optional
from fastapi import APIRouter, Depends, Form, HTTPException, status
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from sqlalchemy.orm import Session
from pydantic import BaseModel, EmailStr, Field
from jose import JWTError, jwt
from passlib.context import CryptContext
from sqlalchemy import func
from google.auth.exceptions import GoogleAuthError
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token

from backend.database import get_db
from backend.models import UserModel, SessionModel

# Security Configuration
SECRET_KEY = os.getenv("JWT_SECRET")
if not SECRET_KEY:
    raise RuntimeError("JWT_SECRET environment variable must be set.")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "").strip()

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")

router = APIRouter()

# Admin role assignment is centralized and based on exact verified email addresses.
from backend.api.v1.admin_auth import is_authorized_admin_email, resolve_user_role

SUPPORTED_BUSINESS_UNITS = (
    "Enterprise Legal",
    "Compliance & Risk",
    "Procurement",
    "Executive Office",
    "Legal",
    "Legal & Compliance",
    "Corporate Strategy",
    "Enterprise",
)


def normalize_business_unit(value: str, *, allow_unknown: bool = False) -> str:
    normalized = (value or "").strip()
    for business_unit in SUPPORTED_BUSINESS_UNITS:
        if business_unit.casefold() == normalized.casefold():
            return business_unit
    if allow_unknown and normalized:
        return normalized
    raise HTTPException(status_code=422, detail="Select a valid business unit.")


# --- Pydantic Schemas ---
class UserRegister(BaseModel):
    email: EmailStr
    password: str
    full_name: str
    business_unit: str = "Enterprise Legal"
    role: str = "Compliance Officer"

class UserLogin(BaseModel):
    email: EmailStr
    password: str

class GoogleLoginRequest(BaseModel):
    credential: str = Field(min_length=1, max_length=8192)
    business_unit: Optional[str] = None

class ProfileUpdate(BaseModel):
    email: Optional[EmailStr] = None
    full_name: Optional[str] = None
    new_password: Optional[str] = None

class Token(BaseModel):
    access_token: str
    token_type: str
    user: dict

# --- Utility Functions ---
def verify_password(plain_password, hashed_password):
    return pwd_context.verify(plain_password, hashed_password)

def get_password_hash(password):
    return pwd_context.hash(password)

def create_access_token(data: dict, expires_delta: Optional[timedelta] = None):
    to_encode = data.copy()
    expire = datetime.utcnow() + (expires_delta or timedelta(minutes=15))
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

# --- Dependency ---
async def get_current_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)):
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        email: str = payload.get("sub")
        if email is None:
            raise credentials_exception
    except JWTError:
        raise credentials_exception

    if is_authorized_admin_email(email) and payload.get("auth_provider") != "google":
        raise credentials_exception
        
    user = db.query(UserModel).filter(UserModel.email == email).first()
    if user is None or not user.is_active:
        raise credentials_exception
    return user

# --- Endpoints ---

@router.get("/business-units")
async def get_business_units(db: Session = Depends(get_db)):
    existing_units = (
        db.query(UserModel.business_unit)
        .distinct()
        .order_by(UserModel.business_unit.asc())
        .all()
    )
    units = {unit for unit in SUPPORTED_BUSINESS_UNITS}
    units.update(
        value.strip()
        for (value,) in existing_units
        if isinstance(value, str) and value.strip()
    )
    return {"business_units": sorted(units, key=str.casefold)}


@router.post("/register", response_model=Token)
async def register(user: UserRegister, db: Session = Depends(get_db)):
    if is_authorized_admin_email(user.email):
        raise HTTPException(
            status_code=403,
            detail="Approved administrator accounts must sign in with Google.",
        )

    existing_user = db.query(UserModel).filter(UserModel.email == user.email).first()
    if existing_user:
        raise HTTPException(status_code=400, detail="Email already registered")
        
    assigned_role = resolve_user_role(user.email, user.role)
    business_unit = normalize_business_unit(user.business_unit)
            
    new_user = UserModel(
        email=user.email,
        full_name=user.full_name,
        password=get_password_hash(user.password),
        business_unit=business_unit,
        role=assigned_role
    )
    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    
    access_token = create_access_token(
        data={"sub": new_user.email, "role": new_user.role}, 
        expires_delta=timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    
    return {
        "access_token": access_token, 
        "token_type": "bearer",
        "user": {
            "email": new_user.email, 
            "full_name": new_user.full_name, 
            "role": new_user.role, 
            "business_unit": new_user.business_unit
        }
    }

@router.post("/login", response_model=Token)
async def login(
    user_credentials: OAuth2PasswordRequestForm = Depends(),
    business_unit: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    user = db.query(UserModel).filter(UserModel.email == user_credentials.username).first()
    if not user or not user.is_active or not verify_password(user_credentials.password, user.password):
        raise HTTPException(status_code=401, detail="Invalid credentials")

    if business_unit and user.business_unit.strip().casefold() != business_unit.strip().casefold():
        raise HTTPException(status_code=403, detail="Selected business unit does not match this account.")

    if is_authorized_admin_email(user.email):
        raise HTTPException(
            status_code=403,
            detail="Approved administrator accounts must sign in with Google.",
        )
    user.last_login = datetime.utcnow()
    db.commit()
    
    access_token = create_access_token(
        data={"sub": user.email, "role": user.role}, 
        expires_delta=timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    
    return {
        "access_token": access_token,
        "token_type": "bearer",
        "user": {
            "email": user.email,
            "full_name": user.full_name,
            "role": user.role,
            "business_unit": user.business_unit
        }
    }

@router.post("/google", response_model=Token)
async def google_login(request: GoogleLoginRequest, db: Session = Depends(get_db)):
    if not GOOGLE_CLIENT_ID:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google Sign-In is not configured for this service.",
        )

    try:
        claims = id_token.verify_oauth2_token(
            request.credential,
            google_requests.Request(),
            GOOGLE_CLIENT_ID,
        )
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Google credential is invalid or expired.",
        )
    except GoogleAuthError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google credential verification is temporarily unavailable.",
        )

    email = claims.get("email", "").strip().lower()
    if not email or claims.get("email_verified") is not True:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="A verified Google account is required.",
        )

    user = db.query(UserModel).filter(func.lower(UserModel.email) == email).first()
    if user and not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This account is disabled.")

    if not user:
        business_unit = normalize_business_unit(request.business_unit or "Enterprise Legal")
        user = UserModel(
            email=email,
            full_name=(claims.get("name") or email.split("@", 1)[0]).strip(),
            password=get_password_hash(secrets.token_urlsafe(32)),
            business_unit=business_unit,
            role=resolve_user_role(email, "Compliance Officer", email_verified=True),
        )
        db.add(user)
    elif (
        request.business_unit
        and user.business_unit.strip().casefold() != request.business_unit.strip().casefold()
    ):
        raise HTTPException(
            status=status.HTTP_403_FORBIDDEN,
            detail="Selected business unit does not match this account.",
        )
    elif is_authorized_admin_email(email) and user.role not in {"Admin", "General Counsel", "Senior Reviewer"}:
        user.role = "Admin"

    user.last_login = datetime.utcnow()
    db.commit()
    db.refresh(user)

    access_token = create_access_token(
        data={"sub": user.email, "role": user.role, "auth_provider": "google"},
        expires_delta=timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES),
    )
    return {
        "access_token": access_token,
        "token_type": "bearer",
        "user": {
            "email": user.email,
            "full_name": user.full_name,
            "role": user.role,
            "business_unit": user.business_unit,
        },
    }

@router.put("/profile")
async def update_profile(
    profile_data: ProfileUpdate, 
    current_user: UserModel = Depends(get_current_user), 
    db: Session = Depends(get_db)
):
    """
    Updates authenticated user's display name and/or password in the database.
    """
    user = db.query(UserModel).filter(UserModel.email == current_user.email).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    # Update Name
    if profile_data.full_name and profile_data.full_name.strip():
        user.full_name = profile_data.full_name.strip()

    # Update Password
    if profile_data.new_password and profile_data.new_password.strip():
        user.password = get_password_hash(profile_data.new_password.strip())

    db.commit()
    db.refresh(user)

    return {
        "status": "success",
        "message": "Profile updated successfully in database",
        "user": {
            "email": user.email,
            "full_name": user.full_name,
            "role": user.role,
            "business_unit": user.business_unit
        }
    }