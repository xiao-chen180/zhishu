"""DB schema 漂移迁移脚本（幂等，可重复执行）

功能：
1. 按 SQLAlchemy 模型补建缺失的表（study_plans / study_plan_steps /
   learning_path_plans / wrong_questions 等）
2. 为旧表补列并修正历史类型：
   - students: role / is_active / last_login / phone
   - student_profiles: background / assessment_status / assess_session_id / last_analyzed_at
   - chat_messages.content -> TEXT
   - exercise_bank.created_by -> UUID
   - wrong_questions: source_type / exercise_bank_id / question_snapshot

连接串取自环境变量或 backend/.env 的 DATABASE_URL（兼容 postgresql+asyncpg://），
不再硬编码本机密码。

用法:
    cd backend && python scripts/migrate_schema_drift.py
    # 或指定库：
    DATABASE_URL=postgresql://user:pass@host:5432/zhishu python scripts/migrate_schema_drift.py
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from dotenv import load_dotenv

# 支持在任意目录执行：显式加载 backend/.env（不覆盖已存在的环境变量）
load_dotenv(Path(__file__).resolve().parents[1] / ".env")

import app.models  # noqa: F401  注册全部模型，供 create_all 使用
from app.core.config import settings
from app.core.database import Base


def _async_url() -> str:
    raw = (settings.DATABASE_URL or "").strip()
    if raw.startswith("postgresql://"):
        return "postgresql+asyncpg://" + raw[len("postgresql://"):]
    if raw.startswith("postgresql+psycopg2://"):
        return "postgresql+asyncpg://" + raw[len("postgresql+psycopg2://"):]
    return raw


# 旧表补列 / 修正（全部 IF NOT EXISTS 或幂等）
COLUMN_FIXES = [
    "ALTER TABLE students ADD COLUMN IF NOT EXISTS role VARCHAR(20) NOT NULL DEFAULT 'student'",
    "ALTER TABLE students ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT true",
    "ALTER TABLE students ADD COLUMN IF NOT EXISTS last_login TIMESTAMP WITH TIME ZONE",
    "ALTER TABLE students ADD COLUMN IF NOT EXISTS phone VARCHAR(20) UNIQUE",
    "ALTER TABLE chat_messages ALTER COLUMN content TYPE TEXT",
    "ALTER TABLE student_profiles ADD COLUMN IF NOT EXISTS background JSONB NOT NULL DEFAULT '{}'",
    "ALTER TABLE student_profiles ADD COLUMN IF NOT EXISTS assessment_status VARCHAR(20) NOT NULL DEFAULT 'pending'",
    "ALTER TABLE student_profiles ADD COLUMN IF NOT EXISTS assess_session_id UUID",
    "ALTER TABLE student_profiles ADD COLUMN IF NOT EXISTS last_analyzed_at TIMESTAMP WITH TIME ZONE",
    "ALTER TABLE wrong_questions ADD COLUMN IF NOT EXISTS source_type VARCHAR(20) NOT NULL DEFAULT 'exercise'",
    "ALTER TABLE wrong_questions ADD COLUMN IF NOT EXISTS exercise_bank_id UUID",
    "ALTER TABLE wrong_questions ADD COLUMN IF NOT EXISTS question_snapshot JSONB",
    "ALTER TABLE wrong_questions ALTER COLUMN exercise_id DROP NOT NULL",
]

INDEX_FIXES = [
    "CREATE INDEX IF NOT EXISTS idx_students_role ON students(role)",
    "CREATE INDEX IF NOT EXISTS idx_students_is_active ON students(is_active)",
    "CREATE INDEX IF NOT EXISTS idx_wq_student ON wrong_questions(student_id)",
    "CREATE INDEX IF NOT EXISTS idx_wq_exercise_bank ON wrong_questions(exercise_bank_id)",
    "CREATE INDEX IF NOT EXISTS idx_wq_source_type ON wrong_questions(source_type)",
]

# 历史列类型修正：exercise_bank.created_by 由 VARCHAR(50) 改为 UUID
TYPE_FIXES = [
    """
    DO $$
    BEGIN
        IF EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name = 'exercise_bank'
              AND column_name = 'created_by'
              AND data_type <> 'uuid'
        ) THEN
            ALTER TABLE exercise_bank
                ALTER COLUMN created_by TYPE UUID USING NULLIF(created_by::text, '')::uuid;
        END IF;
    END $$;
    """,
]


async def migrate():
    engine = create_async_engine(_async_url())
    try:
        async with engine.begin() as conn:
            # 1. 按模型补建缺失的表（已存在的表不受影响）
            await conn.run_sync(Base.metadata.create_all)
            print("[OK] 缺失的表已补建（已存在的表保持不变）")

            # 2. 旧表补列
            for sql in COLUMN_FIXES:
                await conn.execute(text(sql))
            print(f"[OK] 已校验/补齐 {len(COLUMN_FIXES)} 项列变更")

            # 3. 历史类型修正（可能因脏数据失败，不阻断其余迁移）
            for sql in TYPE_FIXES:
                try:
                    await conn.execute(text(sql))
                    print("[OK] 历史列类型已校验/修正")
                except Exception as e:
                    print(f"[WARN] 历史列类型修正失败（请人工检查数据）: {e}")

            # 4. 索引
            for sql in INDEX_FIXES:
                await conn.execute(text(sql))
            print(f"[OK] 已校验/补齐 {len(INDEX_FIXES)} 个索引")

        print("\n[DONE] schema 迁移完成")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(migrate())
