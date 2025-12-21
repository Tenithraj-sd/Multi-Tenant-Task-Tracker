#!/usr/bin/env python3
"""
Smart AI Task Manager - Enhanced Interactive AI Version
Professional multi-tenant task tracker with interactive AI chatbot
"""

from flask import Flask, render_template, request, jsonify, session, redirect, url_for
from flask_cors import CORS
import psycopg2
from psycopg2.extras import RealDictCursor
from datetime import datetime, timedelta
from dotenv import load_dotenv
import json
import uuid
import traceback
import os
import logging
from typing import Dict, List, Optional, Any
import bcrypt
from functools import wraps
from groq import Groq
import re

# ============ CONFIGURATION ============
load_dotenv()

app = Flask(__name__)
CORS(app)
app.secret_key = os.getenv('FLASK_APP_SECRET_KEY', 'fallback-secret-key-please-change')
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=7)
app.config['SESSION_COOKIE_SECURE'] = False
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('app.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

DATABASE_URL = os.getenv("DATABASE_URL")

# Initialize Groq client
try:
    groq_client = Groq(api_key=os.getenv("GROQ_API_KEY"))
    logger.info("✅ Groq AI client initialized successfully")
except Exception as e:
    logger.error(f"❌ Failed to initialize Groq client: {e}")
    groq_client = None

# ============ AUDIT LOGGER ============
class AuditLogger:
    @staticmethod
    def log_action(action: str, resource_type: str, resource_id: str = None, old_values: Dict = None, new_values: Dict = None, user_id: str = None, tenant_id: str = None, ip_address: str = None, user_agent: str = None, metadata: Dict = None):
        try:
            conn = DatabaseManager.get_connection()
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO audit_logs 
                (tenant_id, user_id, action, resource_type, resource_id,
                 old_values, new_values, ip_address, user_agent, metadata)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (
                tenant_id, user_id, action, resource_type, resource_id,
                json.dumps(old_values) if old_values else None,
                json.dumps(new_values) if new_values else None,
                ip_address, user_agent,
                json.dumps(metadata) if metadata else None
            ))
            conn.commit()
            cur.close()
            conn.close()
            logger.info(f"Audit: {action} on {resource_type} by user {user_id}")
            return True
        except Exception as e:
            logger.error(f"Audit logging error: {e}")
            return False

# ============ DATABASE MANAGER ============
class DatabaseManager:
    @staticmethod
    def get_connection():
        try:
            conn = psycopg2.connect(DATABASE_URL, sslmode='require')
            return conn
        except Exception as e:
            logger.error(f"Database connection error: {e}")
            raise
    
    @staticmethod
    def verify_user(email: str, password: str) -> Optional[Dict]:
        try:
            conn = DatabaseManager.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute("""
                SELECT u.id, u.email, u.full_name, u.role, u.tenant_id, u.password_hash,
                       u.is_active, u.is_email_verified, u.department, u.settings,
                       t.name as tenant_name, t.domain
                FROM users u
                JOIN tenants t ON u.tenant_id = t.id
                WHERE u.email = %s AND u.is_active = TRUE AND t.is_active = TRUE;
            """, (email,))
            user = cur.fetchone()
            if user and user['password_hash']:
                if bcrypt.checkpw(password.encode(), user['password_hash'].encode()):
                    cur.execute("""
                        UPDATE users 
                        SET last_login = NOW(), login_count = login_count + 1,
                            updated_at = NOW()
                        WHERE id = %s
                    """, (user['id'],))
                    conn.commit()
                    AuditLogger.log_action(
                        action='login',
                        resource_type='user',
                        resource_id=user['id'],
                        user_id=user['id'],
                        tenant_id=user['tenant_id'],
                        ip_address=request.remote_addr if request else None,
                        user_agent=request.headers.get('User-Agent') if request else None
                    )
                    logger.info(f"User {email} logged in successfully")
                    cur.close()
                    conn.close()
                    return user
            cur.close()
            conn.close()
            logger.warning(f"Failed login attempt for email: {email}")
            return None
        except Exception as e:
            logger.error(f"Login error: {e}")
            return None
    
    @staticmethod
    def create_session(user_id: str, ip_address: str, user_agent: str) -> str:
        try:
            conn = DatabaseManager.get_connection()
            cur = conn.cursor()
            session_token = str(uuid.uuid4())
            device_info = {
                'user_agent': user_agent[:500] if user_agent else None,
                'ip_address': ip_address
            }
            cur.execute("""
                INSERT INTO user_sessions 
                (user_id, session_token, ip_address, user_agent, device_info, expires_at)
                VALUES (%s, %s, %s, %s, %s, NOW() + INTERVAL '24 hours')
                RETURNING session_token;
            """, (user_id, session_token, ip_address, user_agent, json.dumps(device_info)))
            token = cur.fetchone()[0]
            conn.commit()
            cur.close()
            conn.close()
            logger.info(f"Session created for user {user_id}")
            return token
        except Exception as e:
            logger.error(f"Session creation error: {e}")
            return ""
    
    @staticmethod
    def verify_session(session_token: str) -> Optional[Dict]:
        try:
            conn = DatabaseManager.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute("""
                SELECT u.id, u.email, u.full_name, u.role, u.tenant_id,
                       u.is_active, u.is_email_verified, u.department, u.settings,
                       t.name as tenant_name, t.domain, t.settings as tenant_settings
                FROM user_sessions s
                JOIN users u ON s.user_id = u.id
                JOIN tenants t ON u.tenant_id = t.id
                WHERE s.session_token = %s 
                  AND s.is_active = TRUE 
                  AND s.expires_at > NOW()
                  AND u.is_active = TRUE
                  AND t.is_active = TRUE;
            """, (session_token,))
            user = cur.fetchone()
            if user:
                cur.execute("""
                    UPDATE user_sessions 
                    SET last_activity = NOW()
                    WHERE session_token = %s
                """, (session_token,))
                conn.commit()
            cur.close()
            conn.close()
            return user
        except Exception as e:
            logger.error(f"Session verification error: {e}")
            return None
    
    @staticmethod
    def logout_session(session_token: str, user_id: str = None) -> bool:
        try:
            conn = DatabaseManager.get_connection()
            cur = conn.cursor()
            if not user_id:
                cur.execute("SELECT user_id FROM user_sessions WHERE session_token = %s", (session_token,))
                result = cur.fetchone()
                if result:
                    user_id = result[0]
            cur.execute("""
                UPDATE user_sessions 
                SET is_active = FALSE, expires_at = NOW()
                WHERE session_token = %s;
            """, (session_token,))
            success = cur.rowcount > 0
            if success and user_id:
                cur.execute("SELECT tenant_id FROM users WHERE id = %s", (user_id,))
                tenant_result = cur.fetchone()
                if tenant_result:
                    tenant_id = tenant_result[0]
                    AuditLogger.log_action(
                        action='logout',
                        resource_type='user',
                        resource_id=user_id,
                        user_id=user_id,
                        tenant_id=tenant_id,
                        ip_address=request.remote_addr if request else None,
                        user_agent=request.headers.get('User-Agent') if request else None
                    )
            conn.commit()
            cur.close()
            conn.close()
            if success:
                logger.info(f"User {user_id} logged out")
            return success
        except Exception as e:
            logger.error(f"Logout error: {e}")
            return False
    
    @staticmethod
    def get_user_projects(user_id: str, user_role: str, tenant_id: str) -> List[Dict]:
        try:
            conn = DatabaseManager.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            if user_role == 'super_admin':
                cur.execute("""
                    SELECT p.id, p.name, p.description, p.color, p.status,
                           p.created_at, p.start_date, p.end_date, p.tags,
                           t.name as tenant_name, t.domain,
                           u.full_name as created_by_name,
                           COUNT(DISTINCT pm.user_id) as team_size,
                           COUNT(tk.id) as task_count,
                           COUNT(CASE WHEN tk.status = 'completed' THEN 1 END) as completed_count,
                           COUNT(CASE WHEN tk.due_date < CURRENT_DATE AND tk.status NOT IN ('completed', 'archived') THEN 1 END) as overdue_count
                    FROM projects p
                    JOIN tenants t ON p.tenant_id = t.id
                    LEFT JOIN users u ON p.created_by = u.id
                    LEFT JOIN project_members pm ON p.id = pm.project_id
                    LEFT JOIN tasks tk ON p.id = tk.project_id
                    WHERE p.is_active = TRUE AND t.is_active = TRUE
                    GROUP BY p.id, p.name, p.description, p.color, p.status, p.created_at, 
                             p.start_date, p.end_date, p.tags, t.name, t.domain, u.full_name
                    ORDER BY p.created_at DESC;
                """)
            elif user_role == 'tenant_admin':
                cur.execute("""
                    SELECT p.id, p.name, p.description, p.color, p.status,
                           p.created_at, p.start_date, p.end_date, p.tags,
                           u.full_name as created_by_name,
                           COUNT(DISTINCT pm.user_id) as team_size,
                           COUNT(tk.id) as task_count,
                           COUNT(CASE WHEN tk.status = 'completed' THEN 1 END) as completed_count,
                           COUNT(CASE WHEN tk.due_date < CURRENT_DATE AND tk.status NOT IN ('completed', 'archived') THEN 1 END) as overdue_count
                    FROM projects p
                    LEFT JOIN users u ON p.created_by = u.id
                    LEFT JOIN project_members pm ON p.id = pm.project_id
                    LEFT JOIN tasks tk ON p.id = tk.project_id
                    WHERE p.tenant_id = %s AND p.is_active = TRUE
                    GROUP BY p.id, p.name, p.description, p.color, p.status, p.created_at, 
                             p.start_date, p.end_date, p.tags, u.full_name
                    ORDER BY p.created_at DESC;
                """, (tenant_id,))
            else:
                cur.execute("""
                    SELECT p.id, p.name, p.description, p.color, p.status,
                           p.created_at, p.start_date, p.end_date, p.tags,
                           u.full_name as created_by_name,
                           COUNT(DISTINCT pm2.user_id) as team_size,
                           COUNT(tk.id) as task_count,
                           COUNT(CASE WHEN tk.status = 'completed' THEN 1 END) as completed_count,
                           COUNT(CASE WHEN tk.due_date < CURRENT_DATE AND tk.status NOT IN ('completed', 'archived') THEN 1 END) as overdue_count,
                           pm.project_role
                    FROM project_members pm
                    JOIN projects p ON pm.project_id = p.id
                    LEFT JOIN users u ON p.created_by = u.id
                    LEFT JOIN project_members pm2 ON p.id = pm2.project_id
                    LEFT JOIN tasks tk ON p.id = tk.project_id
                    WHERE pm.user_id = %s AND p.is_active = TRUE
                    GROUP BY p.id, p.name, p.description, p.color, p.status, p.created_at, 
                             p.start_date, p.end_date, p.tags, u.full_name, pm.project_role
                    ORDER BY p.created_at DESC;
                """, (user_id,))
            projects = cur.fetchall()
            cur.close()
            conn.close()
            logger.debug(f"Retrieved {len(projects)} projects for user {user_id}")
            return projects
        except Exception as e:
            logger.error(f"Error getting projects: {e}")
            return []
    
    @staticmethod
    def get_dashboard_stats(user_id: str, user_role: str, tenant_id: str) -> Dict:
        try:
            conn = DatabaseManager.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            if user_role in ['super_admin', 'tenant_admin']:
                if user_role == 'super_admin':
                    cur.execute("""
                        SELECT 
                            COUNT(DISTINCT t.id) as total_tenants,
                            COUNT(DISTINCT u.id) as total_users,
                            COUNT(DISTINCT p.id) as total_projects,
                            COUNT(DISTINCT tk.id) as total_tasks,
                            COUNT(DISTINCT CASE WHEN tk.status = 'completed' THEN tk.id END) as completed_tasks,
                            COUNT(DISTINCT CASE WHEN tk.status IN ('pending', 'in_progress') THEN tk.id END) as pending_tasks,
                            COUNT(DISTINCT CASE WHEN tk.due_date < CURRENT_DATE AND tk.status NOT IN ('completed', 'archived') THEN tk.id END) as overdue_tasks,
                            COUNT(DISTINCT CASE WHEN tk.due_date = CURRENT_DATE AND tk.status NOT IN ('completed', 'archived') THEN tk.id END) as today_tasks
                        FROM tenants t
                        LEFT JOIN users u ON t.id = u.tenant_id AND u.is_active = TRUE
                        LEFT JOIN projects p ON t.id = p.tenant_id AND p.is_active = TRUE
                        LEFT JOIN tasks tk ON p.id = tk.project_id
                        WHERE t.is_active = TRUE;
                    """)
                else:
                    cur.execute("""
                        SELECT 
                            COUNT(DISTINCT u.id) as total_users,
                            COUNT(DISTINCT p.id) as total_projects,
                            COUNT(DISTINCT tk.id) as total_tasks,
                            COUNT(DISTINCT CASE WHEN tk.status = 'completed' THEN tk.id END) as completed_tasks,
                            COUNT(DISTINCT CASE WHEN tk.status IN ('pending', 'in_progress') THEN tk.id END) as pending_tasks,
                            COUNT(DISTINCT CASE WHEN tk.due_date < CURRENT_DATE AND tk.status NOT IN ('completed', 'archived') THEN tk.id END) as overdue_tasks,
                            COUNT(DISTINCT CASE WHEN tk.due_date = CURRENT_DATE AND tk.status NOT IN ('completed', 'archived') THEN tk.id END) as today_tasks,
                            ROUND(AVG(tk.actual_hours), 2) as avg_hours_per_task,
                            SUM(tk.actual_hours) as total_hours_logged
                        FROM tenants t
                        LEFT JOIN users u ON t.id = u.tenant_id AND u.is_active = TRUE
                        LEFT JOIN projects p ON t.id = p.tenant_id AND p.is_active = TRUE
                        LEFT JOIN tasks tk ON p.id = tk.project_id
                        WHERE t.id = %s;
                    """, (tenant_id,))
            else:
                cur.execute("""
                    SELECT 
                        COUNT(tk.id) as total_tasks,
                        COUNT(CASE WHEN tk.status = 'completed' THEN 1 END) as completed_tasks,
                        COUNT(CASE WHEN tk.status IN ('pending', 'in_progress') THEN 1 END) as pending_tasks,
                        COUNT(CASE WHEN tk.due_date < CURRENT_DATE AND tk.status NOT IN ('completed', 'archived') THEN 1 END) as overdue_tasks,
                        COUNT(CASE WHEN tk.due_date = CURRENT_DATE AND tk.status NOT IN ('completed', 'archived') THEN 1 END) as today_tasks,
                        COUNT(DISTINCT tk.project_id) as active_projects,
                        ROUND(AVG(tk.actual_hours), 2) as avg_hours_per_task,
                        SUM(tk.actual_hours) as total_hours_logged,
                        COUNT(DISTINCT CASE WHEN tk.priority = 'urgent' THEN tk.id END) as urgent_tasks,
                        COUNT(DISTINCT CASE WHEN tk.priority = 'high' THEN tk.id END) as high_tasks
                    FROM tasks tk
                    JOIN projects p ON tk.project_id = p.id
                    WHERE tk.assignee_id = %s AND p.is_active = TRUE;
                """, (user_id,))
            stats = cur.fetchone()
            cur.execute("""
                SELECT 
                    CASE 
                        WHEN action::text IN ('create', 'update', 'delete') THEN resource_type || ' ' || action::text
                        ELSE action::text
                    END as activity,
                    created_at,
                    resource_type,
                    metadata
                FROM audit_logs 
                WHERE tenant_id = %s AND user_id = %s
                ORDER BY created_at DESC 
                LIMIT 10;
            """, (tenant_id, user_id))
            recent_activity = cur.fetchall()
            cur.close()
            conn.close()
            return {
                'stats': stats or {},
                'recent_activity': recent_activity
            }
        except Exception as e:
            logger.error(f"Error getting dashboard stats: {e}")
            return {'stats': {}, 'recent_activity': []}
    
    @staticmethod
    def get_accessible_tasks(user_id: str, user_role: str, tenant_id: str, project_id: Optional[str] = None, filters: Dict = None) -> List[Dict]:
        try:
            conn = DatabaseManager.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            if user_role == 'super_admin':
                base_query = """
                    SELECT tk.*, p.name as project_name, p.id as project_id, p.color as project_color,
                           u_assignee.full_name as assignee_name, u_assignee.email as assignee_email,
                           u_creator.full_name as creator_name,
                           CASE 
                               WHEN tk.status = 'completed' THEN 'completed'
                               WHEN tk.due_date < CURRENT_DATE AND tk.status != 'completed' THEN 'overdue'
                               WHEN tk.due_date = CURRENT_DATE AND tk.status != 'completed' THEN 'today'
                               ELSE 'pending'
                           END as display_status
                    FROM tasks tk
                    JOIN projects p ON tk.project_id = p.id
                    JOIN tenants t ON p.tenant_id = t.id
                    LEFT JOIN users u_assignee ON tk.assignee_id = u_assignee.id
                    LEFT JOIN users u_creator ON tk.created_by = u_creator.id
                    WHERE p.is_active = TRUE AND t.is_active = TRUE
                """
                params = []
            elif user_role == 'tenant_admin':
                base_query = """
                    SELECT tk.*, p.name as project_name, p.id as project_id, p.color as project_color,
                           u_assignee.full_name as assignee_name, u_assignee.email as assignee_email,
                           u_creator.full_name as creator_name,
                           CASE 
                               WHEN tk.status = 'completed' THEN 'completed'
                               WHEN tk.due_date < CURRENT_DATE AND tk.status != 'completed' THEN 'overdue'
                               WHEN tk.due_date = CURRENT_DATE AND tk.status != 'completed' THEN 'today'
                               ELSE 'pending'
                           END as display_status
                    FROM tasks tk
                    JOIN projects p ON tk.project_id = p.id
                    LEFT JOIN users u_assignee ON tk.assignee_id = u_assignee.id
                    LEFT JOIN users u_creator ON tk.created_by = u_creator.id
                    WHERE p.tenant_id = %s AND p.is_active = TRUE
                """
                params = [tenant_id]
            elif user_role == 'team_lead':
                base_query = """
                    SELECT tk.*, p.name as project_name, p.id as project_id, p.color as project_color,
                           u_assignee.full_name as assignee_name, u_assignee.email as assignee_email,
                           u_creator.full_name as creator_name,
                           CASE 
                               WHEN tk.status = 'completed' THEN 'completed'
                               WHEN tk.due_date < CURRENT_DATE AND tk.status != 'completed' THEN 'overdue'
                               WHEN tk.due_date = CURRENT_DATE AND tk.status != 'completed' THEN 'today'
                               ELSE 'pending'
                           END as display_status
                    FROM tasks tk
                    JOIN projects p ON tk.project_id = p.id
                    JOIN project_members pm ON p.id = pm.project_id AND pm.user_id = %s
                    LEFT JOIN users u_assignee ON tk.assignee_id = u_assignee.id
                    LEFT JOIN users u_creator ON tk.created_by = u_creator.id
                    WHERE p.is_active = TRUE AND pm.project_role IN ('owner', 'team_lead')
                """
                params = [user_id]
            else:
                base_query = """
                    SELECT tk.*, p.name as project_name, p.id as project_id, p.color as project_color,
                           u_assignee.full_name as assignee_name, u_assignee.email as assignee_email,
                           u_creator.full_name as creator_name,
                           CASE 
                               WHEN tk.status = 'completed' THEN 'completed'
                               WHEN tk.due_date < CURRENT_DATE AND tk.status != 'completed' THEN 'overdue'
                               WHEN tk.due_date = CURRENT_DATE AND tk.status != 'completed' THEN 'today'
                               ELSE 'pending'
                           END as display_status
                    FROM tasks tk
                    JOIN projects p ON tk.project_id = p.id
                    LEFT JOIN users u_assignee ON tk.assignee_id = u_assignee.id
                    LEFT JOIN users u_creator ON tk.created_by = u_creator.id
                    WHERE (tk.assignee_id = %s OR tk.created_by = %s) AND p.is_active = TRUE
                """
                params = [user_id, user_id]
            if project_id:
                base_query += " AND tk.project_id = %s"
                params.append(project_id)
            if filters:
                filter_clauses = []
                if filters.get('status'):
                    if isinstance(filters['status'], list):
                        placeholders = ','.join(['%s'] * len(filters['status']))
                        filter_clauses.append(f"tk.status IN ({placeholders})")
                        params.extend(filters['status'])
                    else:
                        filter_clauses.append("tk.status = %s")
                        params.append(filters['status'])
                if filters.get('priority'):
                    if isinstance(filters['priority'], list):
                        placeholders = ','.join(['%s'] * len(filters['priority']))
                        filter_clauses.append(f"tk.priority IN ({placeholders})")
                        params.extend(filters['priority'])
                    else:
                        filter_clauses.append("tk.priority = %s")
                        params.append(filters['priority'])
                if filters.get('assignee_id'):
                    filter_clauses.append("tk.assignee_id = %s")
                    params.append(filters['assignee_id'])
                if filters.get('search'):
                    search_term = f"%{filters['search']}%"
                    filter_clauses.append("(tk.title ILIKE %s OR tk.description ILIKE %s)")
                    params.extend([search_term, search_term])
                if filter_clauses:
                    base_query += " AND " + " AND ".join(filter_clauses)
            base_query += " ORDER BY tk.due_date NULLS LAST, tk.created_at DESC"
            if filters and filters.get('limit'):
                base_query += " LIMIT %s"
                params.append(filters['limit'])
            cur.execute(base_query, params)
            tasks = cur.fetchall()
            for task in tasks:
                cur.execute("""
                    SELECT COUNT(*) as comment_count 
                    FROM task_comments 
                    WHERE task_id = %s
                """, (task['id'],))
                result = cur.fetchone()
                task['comment_count'] = result['comment_count'] if result else 0
            cur.close()
            conn.close()
            logger.debug(f"Retrieved {len(tasks)} tasks for user {user_id}")
            return tasks
        except Exception as e:
            logger.error(f"Error getting tasks: {e}")
            traceback.print_exc()
            return []
    
    @staticmethod
    def create_task(task_data: Dict, user_id: str, user_role: str) -> Dict:
        try:
            conn = DatabaseManager.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute("""
                SELECT p.id, p.tenant_id FROM projects p
                LEFT JOIN project_members pm ON p.id = pm.project_id AND pm.user_id = %s
                WHERE p.id = %s AND p.is_active = TRUE
                AND (%s IN ('super_admin', 'tenant_admin') OR pm.user_id IS NOT NULL)
            """, (user_id, task_data['project_id'], user_role))
            project = cur.fetchone()
            if not project:
                logger.warning(f"User {user_id} attempted to create task in unauthorized project")
                return {'success': False, 'error': 'Project not found or access denied'}
            cur.execute("SELECT tenant_id FROM users WHERE id = %s", (user_id,))
            user_info = cur.fetchone()
            task_id = str(uuid.uuid4())
            task_values = {
                'id': task_id,
                'project_id': task_data['project_id'],
                'title': task_data['title'].strip(),
                'description': task_data.get('description', ''),
                'assignee_id': task_data.get('assignee_id', user_id),
                'created_by': user_id,
                'due_date': task_data.get('due_date'),
                'priority': task_data.get('priority', 'medium'),
                'status': task_data.get('status', 'pending'),
                'estimated_hours': task_data.get('estimated_hours'),
                'tags': task_data.get('tags', []),
                'ai_generated': task_data.get('ai_generated', False),
                'ai_confidence': task_data.get('ai_confidence', 0.0)
            }
            cur.execute("""
                INSERT INTO tasks 
                (id, project_id, title, description, assignee_id, created_by, 
                 due_date, priority, status, estimated_hours, tags, ai_generated, ai_confidence)
                VALUES (%(id)s, %(project_id)s, %(title)s, %(description)s, %(assignee_id)s, %(created_by)s,
                        %(due_date)s, %(priority)s, %(status)s, %(estimated_hours)s, %(tags)s, %(ai_generated)s, %(ai_confidence)s)
                RETURNING id;
            """, task_values)
            new_task_id = cur.fetchone()['id']
            AuditLogger.log_action(
                action='create',
                resource_type='task',
                resource_id=new_task_id,
                old_values=None,
                new_values=task_values,
                user_id=user_id,
                tenant_id=user_info['tenant_id'],
                ip_address=request.remote_addr if request else None,
                user_agent=request.headers.get('User-Agent') if request else None
            )
            conn.commit()
            cur.close()
            conn.close()
            logger.info(f"Task created: {new_task_id} by user {user_id}")
            return {'success': True, 'task_id': new_task_id, 'message': 'Task created successfully'}
        except Exception as e:
            logger.error(f"Error creating task: {e}")
            conn.rollback()
            return {'success': False, 'error': str(e)}
    
    @staticmethod
    def update_task(task_id: str, updates: Dict, user_id: str, user_role: str) -> Dict:
        try:
            if not DatabaseManager._check_task_permission(task_id, user_id, user_role, 'update'):
                logger.warning(f"User {user_id} attempted unauthorized update on task {task_id}")
                return {'success': False, 'error': 'Insufficient permissions'}
            conn = DatabaseManager.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute("""
                SELECT * FROM tasks WHERE id = %s
            """, (task_id,))
            old_task = cur.fetchone()
            if not old_task:
                return {'success': False, 'error': 'Task not found'}
            cur.execute("SELECT tenant_id FROM users WHERE id = %s", (user_id,))
            user_info = cur.fetchone()
            set_clauses = []
            params = []
            new_values = {}
            allowed_fields = ['title', 'description', 'status', 'priority', 'due_date', 'assignee_id', 'estimated_hours', 'actual_hours', 'tags']
            for field in allowed_fields:
                if field in updates and updates[field] is not None:
                    set_clauses.append(f"{field} = %s")
                    params.append(updates[field])
                    new_values[field] = updates[field]
            if 'status' in updates and updates['status'] == 'completed':
                set_clauses.append("completed_at = NOW()")
                new_values['completed_at'] = datetime.now().isoformat()
            set_clauses.append("updated_at = NOW()")
            if not set_clauses:
                return {'success': False, 'error': 'No valid fields to update'}
            params.append(task_id)
            query = f"UPDATE tasks SET {', '.join(set_clauses)} WHERE id = %s RETURNING id;"
            cur.execute(query, params)
            updated = cur.fetchone() is not None
            if updated:
                AuditLogger.log_action(
                    action='update',
                    resource_type='task',
                    resource_id=task_id,
                    old_values=dict(old_task),
                    new_values=new_values,
                    user_id=user_id,
                    tenant_id=user_info['tenant_id'],
                    ip_address=request.remote_addr if request else None,
                    user_agent=request.headers.get('User-Agent') if request else None
                )
            conn.commit()
            cur.close()
            conn.close()
            if updated:
                logger.info(f"Task updated: {task_id} by user {user_id}")
                return {'success': True, 'message': 'Task updated successfully'}
            else:
                return {'success': False, 'error': 'Task update failed'}
        except Exception as e:
            logger.error(f"Error updating task: {e}")
            conn.rollback()
            return {'success': False, 'error': str(e)}
    
    @staticmethod
    def _check_task_permission(task_id: str, user_id: str, user_role: str, action: str) -> bool:
        try:
            conn = DatabaseManager.get_connection()
            cur = conn.cursor()
            if user_role in ['super_admin', 'tenant_admin']:
                cur.execute("SELECT id FROM tasks WHERE id = %s", (task_id,))
                return cur.fetchone() is not None
            elif user_role == 'team_lead':
                cur.execute("""
                    SELECT t.id 
                    FROM tasks t
                    JOIN project_members pm ON t.project_id = pm.project_id
                    WHERE t.id = %s AND pm.user_id = %s 
                    AND pm.project_role IN ('owner', 'team_lead')
                """, (task_id, user_id))
                return cur.fetchone() is not None
            else:
                if action == 'complete':
                    cur.execute("""
                        SELECT id FROM tasks 
                        WHERE id = %s AND assignee_id = %s
                    """, (task_id, user_id))
                    return cur.fetchone() is not None
                elif action in ['update', 'delete']:
                    cur.execute("""
                        SELECT id FROM tasks 
                        WHERE id = %s AND (assignee_id = %s OR created_by = %s)
                    """, (task_id, user_id, user_id))
                    return cur.fetchone() is not None
            cur.close()
            conn.close()
            return False
        except Exception as e:
            logger.error(f"Permission check error: {e}")
            return False
    
    @staticmethod
    def log_ai_command(user_id: str, tenant_id: str, message: str, response: Dict, success: bool = True, error_message: str = None) -> bool:
        try:
            conn = DatabaseManager.get_connection()
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO ai_chat_history 
                (user_id, tenant_id, message, response, command_type, 
                 action_performed, success, error_message, context_snapshot)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (
                user_id,
                tenant_id,
                message,
                json.dumps(response),
                response.get('action', 'none'),
                response.get('action_performed', False),
                success,
                error_message,
                json.dumps({
                    'timestamp': datetime.now().isoformat(),
                    'action': response.get('action', 'none'),
                    'interactive_mode': response.get('interactive_mode', False)
                })
            ))
            AuditLogger.log_action(
                action='ai_command',
                resource_type='ai',
                user_id=user_id,
                tenant_id=tenant_id,
                metadata={
                    'message': message,
                    'response': response,
                    'success': success,
                    'error': error_message,
                    'interactive': response.get('interactive_mode', False)
                },
                ip_address=request.remote_addr if request else None,
                user_agent=request.headers.get('User-Agent') if request else None
            )
            conn.commit()
            cur.close()
            conn.close()
            logger.info(f"AI command logged for user {user_id}: {message[:50]}...")
            return True
        except Exception as e:
            logger.error(f"Error logging AI command: {e}")
            return False

# ============ ENHANCED INTERACTIVE AI CHATBOT MANAGER ============
class EnhancedAIChatbotManager:
    def __init__(self):
        self.client = groq_client
        self.model = "llama-3.1-8b-instant"
        self.user_conversations = {}  # Store conversation states per user
        
    def process_command(self, user_input: str, user_context: Dict, available_data: Dict) -> Dict:
        try:
            if not self.client:
                return self._format_response(
                    "AI service is currently unavailable. Please try again later.",
                    action="none"
                )
            
            user_id = user_context['user_id']
            
            # Check if this is part of an ongoing conversation
            if user_id in self.user_conversations:
                conversation = self.user_conversations[user_id]
                if conversation.get('awaiting_response'):
                    return self._process_followup(user_input, user_context, available_data, conversation)
            
            # Check for simple commands first
            simple_response = self._check_simple_commands(user_input, user_context, available_data)
            if simple_response:
                return simple_response
            
            # Process with AI for complex commands
            return self._process_with_ai(user_input, user_context, available_data)
            
        except Exception as e:
            logger.error(f"AI command processing error: {e}")
            return self._format_response(
                "I encountered an error processing your command. Please try again.",
                action="none",
                error=str(e)
            )
    
    def _process_followup(self, user_input: str, user_context: Dict, available_data: Dict, conversation: Dict) -> Dict:
        """Process follow-up response in an interactive conversation"""
        try:
            conversation_step = conversation.get('conversation_step', 0)
            pending_task_data = conversation.get('pending_task_data', {})
            
            # Update pending data based on conversation step
            if conversation_step == 1:  # Asked for title
                pending_task_data['title'] = user_input
                conversation['conversation_step'] = 2
                return self._format_response(
                    "Great! When is this task due? (e.g., 'tomorrow', 'next Monday', '2024-12-31')",
                    action="ask_followup",
                    interactive_mode=True,
                    pending_data=pending_task_data,
                    followup_question="due_date"
                )
            
            elif conversation_step == 2:  # Asked for due date
                # Parse date input
                due_date = self._parse_date(user_input)
                if not due_date:
                    return self._format_response(
                        "I couldn't understand that date. Please provide a specific date like 'tomorrow', 'next Friday', or '2024-12-31'.",
                        action="ask_followup",
                        interactive_mode=True,
                        pending_data=pending_task_data,
                        followup_question="due_date"
                    )
                pending_task_data['due_date'] = due_date
                conversation['conversation_step'] = 3
                return self._format_response(
                    "What priority should this task have? (Low, Medium, High, Urgent)",
                    action="ask_followup",
                    interactive_mode=True,
                    pending_data=pending_task_data,
                    followup_question="priority"
                )
            
            elif conversation_step == 3:  # Asked for priority
                priority = user_input.lower().strip()
                valid_priorities = ['low', 'medium', 'high', 'urgent']
                if priority not in valid_priorities:
                    return self._format_response(
                        f"Please choose from: {', '.join(valid_priorities).title()}",
                        action="ask_followup",
                        interactive_mode=True,
                        pending_data=pending_task_data,
                        followup_question="priority"
                    )
                pending_task_data['priority'] = priority
                
                # Check if we have projects to choose from
                projects = available_data.get('projects', [])
                if projects and len(projects) > 1:
                    conversation['conversation_step'] = 4
                    project_list = "\n".join([f"{i+1}. {p['name']}" for i, p in enumerate(projects[:5])])
                    return self._format_response(
                        f"Which project should this task belong to?\n\nAvailable projects:\n{project_list}\n\nPlease specify the project name or number.",
                        action="ask_followup",
                        interactive_mode=True,
                        pending_data=pending_task_data,
                        followup_question="project"
                    )
                else:
                    # If only one project, use it
                    if projects:
                        pending_task_data['project_id'] = projects[0]['id']
                    
                    # Final confirmation
                    return self._create_task_confirmation(pending_task_data, user_context)
            
            elif conversation_step == 4:  # Asked for project
                projects = available_data.get('projects', [])
                selected_project = None
                
                # Check if input is a number
                if user_input.isdigit():
                    index = int(user_input) - 1
                    if 0 <= index < len(projects):
                        selected_project = projects[index]
                
                # Check if input matches a project name
                if not selected_project:
                    for project in projects:
                        if project['name'].lower() in user_input.lower():
                            selected_project = project
                            break
                
                if not selected_project:
                    project_list = "\n".join([f"{i+1}. {p['name']}" for i, p in enumerate(projects[:5])])
                    return self._format_response(
                        f"Project not found. Please choose from:\n{project_list}",
                        action="ask_followup",
                        interactive_mode=True,
                        pending_data=pending_task_data,
                        followup_question="project"
                    )
                
                pending_task_data['project_id'] = selected_project['id']
                pending_task_data['project_name'] = selected_project['name']
                
                # Final confirmation
                return self._create_task_confirmation(pending_task_data, user_context)
            
        except Exception as e:
            logger.error(f"Error processing followup: {e}")
            return self._format_response(
                "I encountered an error processing your response. Let's start over.",
                action="none"
            )
    
    def _create_task_confirmation(self, task_data: Dict, user_context: Dict) -> Dict:
        """Create final confirmation for task creation"""
        confirmation_text = f"""
✅ **Task Summary:**
- **Title:** {task_data.get('title', 'Untitled')}
- **Due Date:** {task_data.get('due_date', 'No date')}
- **Priority:** {task_data.get('priority', 'Medium').title()}
- **Project:** {task_data.get('project_name', 'Default Project')}

Shall I create this task? (yes/no)
"""
        
        # Store conversation for confirmation
        user_id = user_context['user_id']
        if user_id not in self.user_conversations:
            self.user_conversations[user_id] = {}
        
        self.user_conversations[user_id].update({
            'awaiting_response': True,
            'conversation_step': 5,  # Awaiting confirmation
            'pending_task_data': task_data,
            'action': 'create_task'
        })
        
        return self._format_response(
            confirmation_text,
            action="ask_confirmation",
            interactive_mode=True,
            pending_data=task_data,
            followup_question="confirmation"
        )
    
    def _parse_date(self, date_str: str) -> Optional[str]:
        """Parse natural language date input"""
        try:
            date_str = date_str.lower().strip()
            
            # Handle relative dates
            if date_str in ['today', 'now']:
                return datetime.now().strftime('%Y-%m-%d')
            elif date_str in ['tomorrow', 'tmrw']:
                return (datetime.now() + timedelta(days=1)).strftime('%Y-%m-%d')
            elif 'next week' in date_str:
                return (datetime.now() + timedelta(days=7)).strftime('%Y-%m-%d')
            
            # Try to parse as YYYY-MM-DD
            try:
                date_obj = datetime.strptime(date_str, '%Y-%m-%d')
                return date_obj.strftime('%Y-%m-%d')
            except:
                pass
            
            # Try other common formats
            formats = ['%m/%d/%Y', '%d/%m/%Y', '%B %d, %Y', '%b %d, %Y']
            for fmt in formats:
                try:
                    date_obj = datetime.strptime(date_str, fmt)
                    return date_obj.strftime('%Y-%m-%d')
                except:
                    continue
            
            return None
        except:
            return None
    
    def _check_simple_commands(self, user_input: str, user_context: Dict, available_data: Dict) -> Optional[Dict]:
        user_input_lower = user_input.lower().strip()
        
        # Help command
        if any(keyword in user_input_lower for keyword in ['help', 'commands', 'what can you do']):
            commands = [
                "• **Create task**: 'Create a new task' - I'll guide you through the process",
                "• **List tasks**: 'Show my tasks', 'What do I have to do?'",
                "• **Task status**: 'Update task status', 'Mark task as complete'",
                "• **Project info**: 'Show my projects', 'What projects am I in?'",
                "• **Statistics**: 'Show my stats', 'How am I doing?'",
                "• **Search**: 'Find tasks about X', 'Show urgent tasks'"
            ]
            return self._format_response(
                "🤖 **I can help you with:**\n" + "\n".join(commands) + 
                "\n\nJust ask me anything! I'll guide you through any process step by step.",
                action="help"
            )
        
        # Create task - start interactive mode
        if any(phrase in user_input_lower for phrase in ['create task', 'add task', 'new task', 'make task']):
            user_id = user_context['user_id']
            self.user_conversations[user_id] = {
                'awaiting_response': True,
                'conversation_step': 1,
                'pending_task_data': {},
                'action': 'create_task'
            }
            return self._format_response(
                "Great! Let's create a new task. What should we name this task?",
                action="ask_followup",
                interactive_mode=True,
                followup_question="title"
            )
        
        # List tasks
        if any(phrase in user_input_lower for phrase in ['list tasks', 'show tasks', 'my tasks', 'what tasks']):
            tasks = available_data.get('tasks', [])
            if not tasks:
                return self._format_response(
                    "You don't have any tasks assigned yet. Would you like to create one?",
                    action="list_tasks"
                )
            
            response = "📋 **Your Tasks:**\n"
            for i, task in enumerate(tasks[:8], 1):
                status_icon = {
                    'completed': '✅',
                    'in_progress': '🔄',
                    'pending': '⏳',
                    'overdue': '⚠️'
                }.get(task.get('display_status', 'pending'), '📝')
                
                priority_icon = {
                    'urgent': '🔥',
                    'high': '⚡',
                    'medium': '📌',
                    'low': '📄'
                }.get(task.get('priority', 'medium'), '📄')
                
                response += f"{i}. {priority_icon} **{task['title']}** {status_icon}\n"
                response += f"   - Status: {task['status'].replace('_', ' ').title()}\n"
                if task.get('due_date'):
                    due_date = datetime.strptime(task['due_date'], '%Y-%m-%d') if isinstance(task['due_date'], str) else task['due_date']
                    days_left = (due_date - datetime.now()).days if isinstance(due_date, datetime) else 0
                    if days_left < 0:
                        response += f"   - ⚠️ Overdue by {abs(days_left)} days\n"
                    elif days_left == 0:
                        response += f"   - 📅 Due today\n"
                    else:
                        response += f"   - 📅 Due in {days_left} days\n"
                response += "\n"
            
            if len(tasks) > 8:
                response += f"... and {len(tasks) - 8} more tasks.\n"
            
            response += "\nYou can say 'complete task X' or 'update task X' to manage your tasks."
            return self._format_response(response, action="list_tasks")
        
        # Show stats
        if any(phrase in user_input_lower for phrase in ['stats', 'statistics', 'dashboard', 'overview']):
            stats = available_data.get('stats', {})
            if not stats:
                return self._format_response(
                    "Statistics are not available at the moment.",
                    action="get_stats"
                )
            
            response = "📊 **Your Dashboard Statistics:**\n\n"
            response += f"• **Total Tasks:** {stats.get('total_tasks', 0)}\n"
            response += f"• **Completed:** {stats.get('completed_tasks', 0)} ✅\n"
            response += f"• **Pending:** {stats.get('pending_tasks', 0)} ⏳\n"
            response += f"• **Overdue:** {stats.get('overdue_tasks', 0)} ⚠️\n"
            
            if stats.get('today_tasks', 0) > 0:
                response += f"• **Due Today:** {stats.get('today_tasks', 0)} 📅\n"
            
            if stats.get('total_hours_logged', 0) > 0:
                response += f"• **Hours Logged:** {stats.get('total_hours_logged', 0)} ⏱️\n"
            
            response += "\nKeep up the good work! 💪"
            return self._format_response(response, action="get_stats")
        
        # Show projects
        if any(phrase in user_input_lower for phrase in ['projects', 'my projects', 'what projects']):
            projects = available_data.get('projects', [])
            if not projects:
                return self._format_response(
                    "You don't have any projects assigned yet.",
                    action="list_projects"
                )
            
            response = "🏢 **Your Projects:**\n\n"
            for i, project in enumerate(projects[:5], 1):
                completion_rate = 0
                if project.get('task_count', 0) > 0:
                    completion_rate = int((project.get('completed_count', 0) / project.get('task_count', 0)) * 100)
                
                response += f"{i}. **{project['name']}**\n"
                response += f"   - Tasks: {project.get('task_count', 0)} total, {project.get('completed_count', 0)} completed\n"
                response += f"   - Team: {project.get('team_size', 0)} members\n"
                if project.get('overdue_count', 0) > 0:
                    response += f"   - ⚠️ {project.get('overdue_count', 0)} overdue tasks\n"
                response += f"   - 📈 {completion_rate}% complete\n\n"
            
            response += "Click on a project in the left column to see its tasks!"
            return self._format_response(response, action="list_projects")
        
        return None
    
    def _process_with_ai(self, user_input: str, user_context: Dict, available_data: Dict) -> Dict:
        try:
            context = self._prepare_ai_context(user_context, available_data)
            
            # Enhanced interactive system prompt
            system_prompt = f"""You are an AI Task Manager Assistant. Be conversational, friendly, and helpful.

USER CONTEXT:
- Name: {user_context.get('full_name', 'User')}
- Role: {user_context['user_role']}
- Tenant: {user_context.get('tenant_name', 'Unknown')}

AVAILABLE DATA:
{context}

YOUR PERSONALITY:
1. Be warm, encouraging, and supportive
2. Use emojis occasionally to make responses friendly
3. Ask clarifying questions when needed
4. Break down complex tasks into simple steps
5. Always confirm before taking actions
6. Use natural, conversational language
7. Suggest next steps proactively

INTERACTION EXAMPLES:
User: "I'm overwhelmed"
AI: "I understand! Let's prioritize. What's the most urgent task? I can help you break it down. 💪"

User: "Create task"
AI: "Great! Let's create a task together. What should we name it? 📝"

User: "Show my tasks"
AI: "Here are your tasks! Which one would you like to focus on first? 📋"

User: "Update task design homepage"
AI: "I found the 'Design Homepage' task. What would you like to update? You can change status, priority, due date, or description. ✏️"

RESPONSE FORMAT (JSON):
{{
    "response": "Your friendly, conversational response",
    "action": "create_task|update_task|complete_task|delete_task|list_tasks|get_stats|list_projects|help|none|ask_followup",
    "interactive_mode": false,
    "task_data": {{}},
    "requires_more_info": false,
    "followup_question": "",
    "suggestions": ["suggestion 1", "suggestion 2"]
}}

IMPORTANT: If the user seems confused or asks for help, provide clear guidance and suggest next steps."""
            
            completion = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_input}
                ],
                temperature=0.7,
                max_completion_tokens=600,
                top_p=1,
                stream=False,
                stop=None,
                response_format={"type": "json_object"}
            )
            
            ai_response = completion.choices[0].message.content
            parsed_result = json.loads(ai_response)
            
            # Add interactive mode if asking follow-up
            if parsed_result.get('requires_more_info'):
                parsed_result['interactive_mode'] = True
                user_id = user_context['user_id']
                self.user_conversations[user_id] = {
                    'awaiting_response': True,
                    'action': parsed_result.get('action', 'none')
                }
            
            return parsed_result
            
        except json.JSONDecodeError as e:
            logger.error(f"AI JSON decode error: {e}")
            return self._format_response(
                "Hmm, I had trouble understanding that. Could you rephrase? 😊",
                action="none"
            )
        except Exception as e:
            logger.error(f"AI processing error: {e}")
            return self._format_response(
                "Oops! Something went wrong. Let's try again. 🔄",
                action="none"
            )
    
    def _prepare_ai_context(self, user_context: Dict, available_data: Dict) -> str:
        context = []
        
        # Projects
        projects = available_data.get('projects', [])
        if projects:
            context.append("AVAILABLE PROJECTS:")
            for i, project in enumerate(projects[:3], 1):
                task_count = project.get('task_count', 0)
                completed = project.get('completed_count', 0)
                completion = int((completed / task_count * 100)) if task_count > 0 else 0
                context.append(f"{i}. {project['name']} ({completion}% complete, {task_count} tasks)")
        
        # Recent tasks
        tasks = available_data.get('tasks', [])
        if tasks:
            context.append("\nRECENT TASKS:")
            for i, task in enumerate(tasks[:3], 1):
                status = task['status'].replace('_', ' ').title()
                priority = task.get('priority', 'medium').title()
                context.append(f"{i}. {task['title']} - {status} ({priority} priority)")
        
        # User stats
        stats = available_data.get('stats', {})
        if stats:
            context.append("\nYOUR STATS:")
            context.append(f"• Total Tasks: {stats.get('total_tasks', 0)}")
            context.append(f"• Completed: {stats.get('completed_tasks', 0)}")
            context.append(f"• Pending: {stats.get('pending_tasks', 0)}")
            if stats.get('overdue_tasks', 0) > 0:
                context.append(f"• Overdue: {stats.get('overdue_tasks', 0)} ⚠️")
        
        return "\n".join(context)
    
    def _format_response(self, message: str, action: str = "none", interactive_mode: bool = False, 
                        pending_data: Dict = None, followup_question: str = None, suggestions: List = None) -> Dict:
        return {
            "response": message,
            "action": action,
            "interactive_mode": interactive_mode,
            "task_data": pending_data or {},
            "requires_more_info": interactive_mode,
            "followup_question": followup_question or "",
            "suggestions": suggestions or [],
            "metadata": {
                "timestamp": datetime.now().isoformat(),
                "response_type": "interactive" if interactive_mode else "standard"
            }
        }
    
    def execute_ai_action(self, ai_response: Dict, user: Dict, user_input: str = None) -> Dict:
        action = ai_response.get('action')
        task_data = ai_response.get('task_data', {})
        
        # Handle confirmation responses
        if user_input and user_input.lower() in ['yes', 'y', 'confirm', 'ok']:
            if action == 'create_task' and task_data:
                # Finalize task creation
                user_id = user['id']
                if user_id in self.user_conversations:
                    conversation = self.user_conversations[user_id]
                    pending_data = conversation.get('pending_task_data', {})
                    
                    if not pending_data.get('project_id'):
                        # Get user's first project if none specified
                        projects = DatabaseManager.get_user_projects(user['id'], user['role'], user['tenant_id'])
                        if projects:
                            pending_data['project_id'] = projects[0]['id']
                    
                    result = DatabaseManager.create_task(pending_data, user['id'], user['role'])
                    
                    # Clear conversation
                    if user_id in self.user_conversations:
                        del self.user_conversations[user_id]
                    
                    return result
        
        try:
            if action == 'create_task' and task_data:
                if not task_data.get('title'):
                    return {'success': False, 'error': 'Task title is required'}
                if not task_data.get('project_id'):
                    projects = DatabaseManager.get_user_projects(user['id'], user['role'], user['tenant_id'])
                    if projects:
                        task_data['project_id'] = projects[0]['id']
                    else:
                        return {'success': False, 'error': 'No projects available'}
                task_data['created_by'] = user['id']
                task_data['assignee_id'] = task_data.get('assignee_id', user['id'])
                result = DatabaseManager.create_task(task_data, user['id'], user['role'])
                return result
            elif action == 'update_task':
                task_id = task_data.get('task_id')
                if not task_id:
                    # Try to find task by title
                    tasks = DatabaseManager.get_accessible_tasks(user['id'], user['role'], user['tenant_id'])
                    for task in tasks:
                        if task['title'].lower() in user_input.lower() if user_input else False:
                            task_id = task['id']
                            break
                    if not task_id:
                        return {'success': False, 'error': 'Task not found. Please specify which task.'}
                updates = {k: v for k, v in task_data.items() if k != 'task_id'}
                if not updates:
                    return {'success': False, 'error': 'No updates provided'}
                result = DatabaseManager.update_task(task_id, updates, user['id'], user['role'])
                return result
            elif action == 'complete_task':
                task_id = task_data.get('task_id')
                if not task_id:
                    # Try to find task by title
                    tasks = DatabaseManager.get_accessible_tasks(user['id'], user['role'], user['tenant_id'])
                    for task in tasks:
                        if task['title'].lower() in user_input.lower() if user_input else False:
                            task_id = task['id']
                            break
                    if not task_id:
                        return {'success': False, 'error': 'Task not found. Please specify which task.'}
                result = DatabaseManager.update_task(
                    task_id, 
                    {'status': 'completed', 'completed_at': datetime.now().isoformat()}, 
                    user['id'], 
                    user['role']
                )
                return result
            else:
                return {'success': True, 'message': 'No action required', 'action': action}
        except Exception as e:
            logger.error(f"AI action execution error: {e}")
            return {'success': False, 'error': str(e)}

# Initialize enhanced chatbot
enhanced_ai_chatbot = EnhancedAIChatbotManager()

# ============ AUTHENTICATION ============
def require_auth(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        session_token = session.get('session_token')
        if not session_token:
            return jsonify({'error': 'Authentication required'}), 401
        user = DatabaseManager.verify_session(session_token)
        if not user:
            session.clear()
            return jsonify({'error': 'Invalid or expired session'}), 401
        request.user = user
        return f(*args, **kwargs)
    return decorated_function

def require_role(*allowed_roles):
    def decorator(f):
        @wraps(f)
        @require_auth
        def decorated_function(*args, **kwargs):
            if request.user['role'] not in allowed_roles:
                return jsonify({'error': 'Insufficient permissions'}), 403
            return f(*args, **kwargs)
        return decorated_function
    return decorator

# ============ FLASK ROUTES ============
@app.route('/')
def index():
    user = get_current_user()
    if user:
        return redirect(url_for('dashboard'))
    return redirect(url_for('login'))

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'GET':
        return render_template('login.html')
    try:
        email = request.form.get('email', '').strip()
        password = request.form.get('password', '')
        if not email or not password:
            return render_template('login.html', error="Email and password are required")
        user = DatabaseManager.verify_user(email, password)
        if not user:
            logger.warning(f"Failed login attempt for email: {email}")
            return render_template('login.html', error="Invalid credentials or account inactive")
        session_token = DatabaseManager.create_session(
            user['id'], 
            request.remote_addr, 
            request.headers.get('User-Agent', '')
        )
        if session_token:
            session['session_token'] = session_token
            session['user_id'] = user['id']
            session.permanent = True
            logger.info(f"User {email} logged in successfully")
            return redirect(url_for('dashboard'))
        else:
            return render_template('login.html', error="Failed to create session")
    except Exception as e:
        logger.error(f"Login error: {e}")
        return render_template('login.html', error="An error occurred during login")

@app.route('/logout')
@require_auth
def logout():
    session_token = session.get('session_token')
    user_id = session.get('user_id')
    if session_token:
        DatabaseManager.logout_session(session_token, user_id)
    session.clear()
    logger.info(f"User {user_id} logged out")
    return redirect(url_for('login'))

@app.route('/dashboard')
@require_auth
def dashboard():
    user = request.user
    try:
        dashboard_stats = DatabaseManager.get_dashboard_stats(
            user['id'], user['role'], user['tenant_id']
        )
        projects = DatabaseManager.get_user_projects(
            user['id'], user['role'], user['tenant_id']
        )
        recent_tasks = DatabaseManager.get_accessible_tasks(
            user['id'], user['role'], user['tenant_id'],
            filters={'limit': 50}
        )
        return render_template('dashboard.html',
                             user=user,
                             projects=projects[:8],
                             tasks=recent_tasks,
                             stats=dashboard_stats['stats'])
    except Exception as e:
        logger.error(f"Dashboard error: {e}")
        return render_template('dashboard.html', 
                             user=user,
                             projects=[],
                             tasks=[],
                             stats={},
                             error=str(e))

# ============ API ENDPOINTS ============
@app.route('/api/dashboard/stats', methods=['GET'])
@require_auth
def get_dashboard_stats_api():
    try:
        user = request.user
        stats = DatabaseManager.get_dashboard_stats(
            user['id'], user['role'], user['tenant_id']
        )
        return jsonify({
            'success': True,
            'stats': stats['stats']
        })
    except Exception as e:
        logger.error(f"Dashboard stats API error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/projects', methods=['GET'])
@require_auth
def get_projects_api():
    try:
        user = request.user
        projects = DatabaseManager.get_user_projects(
            user['id'], user['role'], user['tenant_id']
        )
        return jsonify({
            'success': True,
            'projects': projects
        })
    except Exception as e:
        logger.error(f"Projects API error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/tasks', methods=['GET'])
@require_auth
def get_tasks_api():
    try:
        user = request.user
        filters = {}
        project_id = request.args.get('project_id')
        status = request.args.get('status')
        priority = request.args.get('priority')
        search = request.args.get('search')
        limit = request.args.get('limit', type=int)
        if project_id:
            filters['project_id'] = project_id
        if status:
            filters['status'] = status.split(',') if ',' in status else status
        if priority:
            filters['priority'] = priority.split(',') if ',' in priority else priority
        if search:
            filters['search'] = search
        if limit:
            filters['limit'] = limit
        tasks = DatabaseManager.get_accessible_tasks(
            user['id'], user['role'], user['tenant_id'],
            filters=filters
        )
        return jsonify({
            'success': True,
            'tasks': tasks,
            'count': len(tasks)
        })
    except Exception as e:
        logger.error(f"Tasks API error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/tasks', methods=['POST'])
@require_auth
def create_task_api():
    try:
        user = request.user
        data = request.json
        if not data.get('title') or not data.get('project_id'):
            return jsonify({'success': False, 'error': 'Title and project are required'}), 400
        result = DatabaseManager.create_task(data, user['id'], user['role'])
        if result['success']:
            return jsonify(result)
        else:
            return jsonify(result), 403
    except Exception as e:
        logger.error(f"Create task API error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/tasks/<task_id>', methods=['PUT'])
@require_auth
def update_task_api(task_id):
    try:
        user = request.user
        data = request.json
        if not data:
            return jsonify({'success': False, 'error': 'No data provided'}), 400
        result = DatabaseManager.update_task(task_id, data, user['id'], user['role'])
        if result['success']:
            return jsonify(result)
        else:
            return jsonify(result), 403
    except Exception as e:
        logger.error(f"Update task API error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/tasks/<task_id>/complete', methods=['PUT'])
@require_auth
def complete_task_api(task_id):
    try:
        user = request.user
        result = DatabaseManager.update_task(
            task_id, 
            {'status': 'completed', 'completed_at': datetime.now().isoformat()}, 
            user['id'], 
            user['role']
        )
        if result['success']:
            return jsonify(result)
        else:
            return jsonify(result), 403
    except Exception as e:
        logger.error(f"Complete task API error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

# ============ ENHANCED AI CHATBOT ENDPOINTS ============
@app.route('/api/ai/command', methods=['POST'])
@require_auth
def ai_command_api():
    try:
        user = request.user
        data = request.json
        user_message = data.get('message', '').strip()
        context = data.get('context', {})
        
        if not user_message:
            return jsonify({'success': False, 'error': 'Message is required'}), 400
        
        logger.info(f"AI command from user {user['id']}: {user_message[:100]}...")
        
        # Get user data for AI context
        projects = DatabaseManager.get_user_projects(
            user['id'], user['role'], user['tenant_id']
        )
        tasks = DatabaseManager.get_accessible_tasks(
            user['id'], user['role'], user['tenant_id'],
            filters={'limit': 20}
        )
        dashboard_stats = DatabaseManager.get_dashboard_stats(
            user['id'], user['role'], user['tenant_id']
        )
        
        user_context = {
            'user_id': user['id'],
            'user_role': user['role'],
            'tenant_id': user['tenant_id'],
            'tenant_name': user.get('tenant_name', 'Unknown'),
            'full_name': user.get('full_name', 'User')
        }
        
        available_data = {
            'projects': projects,
            'tasks': tasks,
            'stats': dashboard_stats['stats'],
            'user': user
        }
        
        # Check if this is a confirmation for an ongoing conversation
        if context.get('is_confirmation'):
            ai_response = {
                'response': 'Task created successfully! 🎉',
                'action': 'create_task',
                'task_data': context.get('task_data', {})
            }
            action_performed = True
        else:
            # Process with enhanced AI
            ai_response = enhanced_ai_chatbot.process_command(user_message, user_context, available_data)
            action_performed = False
        
        execution_result = None
        if ai_response.get('action') != 'none' and not ai_response.get('requires_more_info'):
            execution_result = enhanced_ai_chatbot.execute_ai_action(ai_response, user, user_message)
            if execution_result and execution_result.get('success'):
                action_performed = True
                ai_response['action_performed'] = True
                ai_response['execution_result'] = execution_result
        
        # Log the interaction
        DatabaseManager.log_ai_command(
            user_id=user['id'],
            tenant_id=user['tenant_id'],
            message=user_message,
            response=ai_response,
            success=execution_result.get('success', True) if execution_result else True,
            error_message=execution_result.get('error') if execution_result else None
        )
        
        return jsonify({
            'success': True,
            'ai_response': ai_response,
            'action_performed': action_performed,
            'execution_result': execution_result
        })
    except Exception as e:
        logger.error(f"AI command API error: {e}")
        traceback.print_exc()
        return jsonify({
            'success': False,
            'error': str(e),
            'ai_response': {
                'response': "Sorry, I encountered an error processing your request. Please try again. 🔄",
                'action': 'none',
                'interactive_mode': False
            }
        }), 500

@app.route('/api/ai/history', methods=['GET'])
@require_auth
def get_ai_history():
    try:
        user = request.user
        limit = request.args.get('limit', 20, type=int)
        conn = DatabaseManager.get_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("""
            SELECT message, response, success, created_at
            FROM ai_chat_history
            WHERE user_id = %s AND tenant_id = %s
            ORDER BY created_at DESC
            LIMIT %s
        """, (user['id'], user['tenant_id'], limit))
        history = cur.fetchall()
        cur.close()
        conn.close()
        return jsonify({
            'success': True,
            'history': history,
            'count': len(history)
        })
    except Exception as e:
        logger.error(f"AI history API error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/quick-commands', methods=['GET'])
@require_auth
def get_quick_commands():
    try:
        commands = [
            "Create a new task",
            "Show my overdue tasks",
            "Mark task as completed",
            "Create task due tomorrow",
            "What projects do I have?",
            "Show tasks due today",
            "Create high priority task",
            "List all my pending tasks",
            "Show dashboard statistics",
            "Update task priority to urgent",
            "How am I doing?",
            "What should I work on?"
        ]
        return jsonify({
            'success': True,
            'commands': commands
        })
    except Exception as e:
        logger.error(f"Quick commands API error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/notifications', methods=['GET'])
@require_auth
def get_notifications():
    try:
        user = request.user
        overdue_tasks = DatabaseManager.get_accessible_tasks(
            user['id'], user['role'], user['tenant_id'],
            filters={'status': 'pending'}
        )
        overdue_tasks_filtered = []
        for task in overdue_tasks:
            due_date = task.get('due_date')
            if due_date:
                if isinstance(due_date, str):
                    due_date = datetime.strptime(due_date, '%Y-%m-%d').date()
                elif isinstance(due_date, datetime):
                    due_date = due_date.date()
                if due_date < datetime.now().date():
                    overdue_tasks_filtered.append(task)
        
        notifications = []
        for task in overdue_tasks_filtered[:5]:
            notifications.append({
                'id': str(uuid.uuid4()),
                'type': 'overdue',
                'message': f'Task "{task["title"]}" is overdue',
                'task_id': task['id'],
                'created_at': datetime.now().isoformat(),
                'read': False
            })
        return jsonify({
            'success': True,
            'notifications': notifications,
            'count': len(notifications)
        })
    except Exception as e:
        logger.error(f"Notifications API error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/report/overall', methods=['GET'])
@require_auth
def get_overall_report():
    try:
        user = request.user
        # Get all tasks for report
        tasks = DatabaseManager.get_accessible_tasks(
            user['id'], user['role'], user['tenant_id'],
            filters={'limit': 500}
        )
        
        # Calculate report data
        total_tasks = len(tasks)
        completed_tasks = sum(1 for t in tasks if t['status'] == 'completed')
        pending_tasks = sum(1 for t in tasks if t['status'] in ['pending', 'in_progress'])
        overdue_tasks = sum(1 for t in tasks if t.get('due_date') and 
                          datetime.strptime(t['due_date'], '%Y-%m-%d').date() < datetime.now().date() and 
                          t['status'] != 'completed')
        
        # Group by project
        projects = {}
        for task in tasks:
            project_name = task.get('project_name', 'Unknown')
            if project_name not in projects:
                projects[project_name] = {
                    'total': 0,
                    'completed': 0,
                    'pending': 0,
                    'overdue': 0
                }
            projects[project_name]['total'] += 1
            if task['status'] == 'completed':
                projects[project_name]['completed'] += 1
            else:
                projects[project_name]['pending'] += 1
                if task.get('due_date') and datetime.strptime(task['due_date'], '%Y-%m-%d').date() < datetime.now().date():
                    projects[project_name]['overdue'] += 1
        
        # Priority distribution
        priority_dist = {'urgent': 0, 'high': 0, 'medium': 0, 'low': 0}
        for task in tasks:
            priority = task.get('priority', 'medium')
            if priority in priority_dist:
                priority_dist[priority] += 1
        
        return jsonify({
            'success': True,
            'report': {
                'summary': {
                    'total_tasks': total_tasks,
                    'completed_tasks': completed_tasks,
                    'pending_tasks': pending_tasks,
                    'overdue_tasks': overdue_tasks,
                    'completion_rate': round((completed_tasks / total_tasks * 100) if total_tasks > 0 else 0, 1)
                },
                'projects': projects,
                'priority_distribution': priority_dist,
                'generated_at': datetime.now().isoformat()
            }
        })
    except Exception as e:
        logger.error(f"Report API error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/health', methods=['GET'])
def health_check():
    try:
        conn = DatabaseManager.get_connection()
        cur = conn.cursor()
        cur.execute("SELECT 1;")
        cur.close()
        conn.close()
        ai_status = "connected" if groq_client else "disconnected"
        import sys
        import platform
        return jsonify({
            'status': 'healthy',
            'services': {
                'database': 'connected',
                'ai_service': ai_status,
                'web_server': 'running'
            },
            'system': {
                'python_version': sys.version,
                'platform': platform.platform(),
                'uptime': datetime.now().isoformat()
            },
            'timestamp': datetime.now().isoformat()
        })
    except Exception as e:
        logger.error(f"Health check error: {e}")
        return jsonify({'status': 'unhealthy', 'error': str(e)}), 500

# ============ HELPER FUNCTIONS ============
def get_current_user():
    session_token = session.get('session_token')
    if session_token:
        return DatabaseManager.verify_session(session_token)
    return None

# ============ ERROR HANDLERS ============
@app.errorhandler(404)
def not_found_error(error):
    logger.warning(f"404 error: {request.path}")
    if request.path.startswith('/api/'):
        return jsonify({'success': False, 'error': 'Endpoint not found'}), 404
    return render_template('error.html', error="Page not found"), 404

@app.errorhandler(500)
def internal_error(error):
    logger.error(f"500 error: {error}")
    if request.path.startswith('/api/'):
        return jsonify({'success': False, 'error': 'Internal server error'}), 500
    return render_template('error.html', error="Internal server error"), 500

@app.errorhandler(401)
def unauthorized_error(error):
    if request.path.startswith('/api/'):
        return jsonify({'success': False, 'error': 'Authentication required'}), 401
    return redirect(url_for('login'))

@app.errorhandler(403)
def forbidden_error(error):
    if request.path.startswith('/api/'):
        return jsonify({'success': False, 'error': 'Insufficient permissions'}), 403
    return render_template('error.html', error="Access forbidden"), 403

# ============ MAIN ============
if __name__ == '__main__':
    print("\n" + "="*60)
    print("🚀 ENHANCED AI TASK MANAGER - INTERACTIVE AI EDITION")
    print("="*60)
    print(f"🌐 Server: http://localhost:5000")
    print(f"🤖 AI Model: Enhanced Interactive Assistant")
    print(f"🔐 RBAC Roles: Super Admin, Tenant Admin, Team Lead, User")
    print(f"📊 Fixed Layout: Three-column dashboard")
    print(f"💬 AI Features: Interactive task creation with follow-up questions")
    print("="*60)
    if not os.getenv("GROQ_API_KEY"):
        print("⚠️  Warning: GROQ_API_KEY not set in .env file")
        print("   AI features will not work without an API key")
    if not os.getenv("DATABASE_URL"):
        print("❌ Error: DATABASE_URL not set in .env file")
        print("   Please run: python setup.py first")
        exit(1)
    try:
        conn = DatabaseManager.get_connection()
        cur = conn.cursor()
        cur.execute("SELECT EXISTS(SELECT 1 FROM tenants LIMIT 1);")
        has_data = cur.fetchone()[0]
        cur.close()
        conn.close()
        if not has_data:
            print("⚠️  Database appears empty. Run: python setup.py")
    except Exception as e:
        print(f"❌ Database connection error: {e}")
        print("   Please check your DATABASE_URL in .env file")
        exit(1)
    print("\n✅ All checks passed!")
    print("🚀 Starting server...")
    print("="*60)
    app.run(debug=True, host='0.0.0.0', port=5000)