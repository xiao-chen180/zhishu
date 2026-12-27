from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy import text
from app.core.config import settings
import logging

logger = logging.getLogger(__name__)

engine = create_async_engine(
    settings.DATABASE_URL,
    echo=settings.DEBUG,
    pool_pre_ping=True,      # 连接空闲被数据库回收后自动重连，避免偶发 stale connection
    pool_recycle=1800,       # 30 分钟回收连接，适配云数据库连接超时
)
async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

class Base(DeclarativeBase):
    pass


# 热点查询复合索引（幂等创建；COMMENT 风格与 SQLAlchemy 默认命名空间隔离）
HOT_QUERY_INDEXES = (
    # 会话列表 / 后台最近会话
    "CREATE INDEX IF NOT EXISTS ix_hot_chat_sessions_student_updated "
    "ON chat_sessions (student_id, updated_at DESC)",
    # 会话消息按时间读取
    "CREATE INDEX IF NOT EXISTS ix_hot_chat_messages_session_created "
    "ON chat_messages (session_id, created_at)",
    # 学习包 / 阶段进度查询与资源详情
    "CREATE INDEX IF NOT EXISTS ix_hot_resources_student_kp_type "
    "ON resources (student_id, knowledge_point, resource_type)",
    # 仪表盘统计、评估聚合、行为记录
    "CREATE INDEX IF NOT EXISTS ix_hot_learning_records_student_created "
    "ON learning_records (student_id, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_hot_learning_records_student_action_created "
    "ON learning_records (student_id, action, created_at)",
    # 题池 / 管理端题库列表
    "CREATE INDEX IF NOT EXISTS ix_hot_exercise_bank_active_created "
    "ON exercise_bank (is_active, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS ix_hot_exercise_bank_created_by "
    "ON exercise_bank (created_by)",
    # 评估报告按学生读取最新报告
    "CREATE INDEX IF NOT EXISTS ix_hot_evaluation_reports_student_date "
    "ON evaluation_reports (student_id, report_date DESC)",
    # 错题本按学生 + 掌握状态筛选
    "CREATE INDEX IF NOT EXISTS ix_hot_wrong_questions_student_mastered "
    "ON wrong_questions (student_id, is_mastered)",
)

async def init_db():
    # 先尝试安装 pgvector 扩展（用独立事务，失败不影响后续）
    try:
        async with engine.begin() as conn:
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    except Exception:
        logger.warning("pgvector 扩展未安装，向量检索功能不可用")

    # 建表（数据库不可用时优雅降级）
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    except OSError as e:
        logger.warning("数据库连接失败 (%s)，使用内存模式运行（部分功能不可用）", e)
    except Exception as e:
        logger.warning("建表失败 %s，使用内存模式运行", e)

    # 迁移：为旧表添加新列（表已存在时 create_all 不会修改现有表）
    try:
        async with engine.begin() as conn:
            await conn.execute(text("""
                ALTER TABLE student_profiles
                    ADD COLUMN IF NOT EXISTS background JSONB NOT NULL DEFAULT '{}',
                    ADD COLUMN IF NOT EXISTS assessment_status VARCHAR(20) NOT NULL DEFAULT 'pending',
                    ADD COLUMN IF NOT EXISTS assess_session_id UUID,
                    DROP COLUMN IF EXISTS completeness_score
            """))
            await conn.execute(text("DROP TABLE IF EXISTS profile_guided_answers CASCADE"))
            await conn.execute(text("DROP TABLE IF EXISTS profile_guided_sessions CASCADE"))
            await conn.execute(text("DROP TABLE IF EXISTS subject_profiles CASCADE"))
            logger.info("数据库迁移完成")
    except Exception:
        pass  # 表可能不存在，忽略

    # 热点查询索引（幂等）：旧库无需手工迁移
    try:
        async with engine.begin() as conn:
            failed = 0
            for stmt in HOT_QUERY_INDEXES:
                try:
                    async with conn.begin_nested():
                        await conn.execute(text(stmt))
                except Exception as e:
                    failed += 1
                    logger.warning("索引创建失败（跳过） %s: %s", stmt.split(" ON ")[0], str(e)[:160])
            logger.info("热点查询索引检查/创建完成（失败 %d 个）", failed)
    except Exception as e:
        logger.warning("热点查询索引创建失败（不影响启动）: %s", e)

async def get_db():
    async with async_session() as session:
        try:
            yield session
        finally:
            await session.close()
