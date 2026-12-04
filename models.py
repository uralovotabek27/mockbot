import os
import datetime
from sqlalchemy import create_engine, Column, Integer, String, Boolean, DateTime, JSON, ForeignKey, Float
from sqlalchemy.orm import declarative_base, sessionmaker, relationship

# Bazaga ulanish
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./mock_test.db")
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False} if "sqlite" in DATABASE_URL else {})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

class Test(Base):
    __tablename__ = "tests"
    id = Column(Integer, primary_key=True)
    name = Column(String)
    time_limit = Column(Integer, default=60) # minutlarda
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    questions = relationship("Question", back_populates="test", cascade="all, delete-orphan")

class Question(Base):
    __tablename__ = "questions"
    id = Column(Integer, primary_key=True)
    test_id = Column(Integer, ForeignKey("tests.id"))
    number = Column(Integer)
    qtype = Column(String) # 'choice' yoki 'pair'
    text = Column(String, default="")
    options = Column(JSON, default=list)
    correct_a = Column(String, default="")
    correct_b = Column(String, default="")
    test = relationship("Test", back_populates="questions")

class Result(Base):
    __tablename__ = "results"
    id = Column(Integer, primary_key=True)
    test_id = Column(Integer, ForeignKey("tests.id"))
    user_id = Column(Integer)
    user_name = Column(String)
    user_handle = Column(String)
    answers = Column(JSON)
    raw_score = Column(Float)
    scale_score = Column(Float)
    level = Column(String)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

# Jadvallarni yaratish
Base.metadata.create_all(bind=engine)