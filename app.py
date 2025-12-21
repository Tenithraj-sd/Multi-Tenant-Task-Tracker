#!/usr/bin/env python3
"""
Smart AI Task Manager - Enhanced Role-Based Multi-tenant System
Professional task tracker with strict role-based access control
"""

from flask import Flask, render_template, request, jsonify, session, redirect, url_for
from flask_cors import CORS
import psycopg2
from psycopg2.extras import RealDictCursor, DictCursor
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

# ============ STRICT PERMISSIONS MATRIX ============
STRICT_PERMISSIONS = {
    "super_admin": {
        "see_company_list": True,
        "delete_company": True,
        "see_projects": False,
        "create_project": False,
        "delete_project": False,
        "add_users": False,
        "promote_to_team_lead": False,
        "assign_tasks": False,
        "reassign_tasks": False,
        "create_tasks": False,
        "update_tasks": False,
        "delete_tasks": False,
        "view_workload": False,
        "ai_data_access": "none"
    },
    "tenant_admin": {
        "see_company_list": False,
        "delete_company": False,
        "see_projects": "all_in_tenant",
        "create_project": True,
        "delete_project": True,
        "add_users": True,
        "promote_to_team_lead": True,
        "assign_tasks": "any_user",
        "reassign_tasks": "any_task",
        "create_tasks": "any",
        "update_tasks": "any",
        "delete_tasks": "any",
        "view_workload": "all_users",
        "ai_data_access": "full_tenant"
    },
    "team_lead": {
        "see_company_list": False,
        "delete_company": False,
        "see_projects": "assigned_only",
        "create_project": False,
        "delete_project": False,
        "add_users": False,
        "promote_to_team_lead": False,
        "assign_tasks": "project_users",
        "reassign_tasks": "project_users",
        "create_tasks": "project_only",
        "update_tasks": "project_only",
        "delete_tasks": "project_only",
        "view_workload": "project_team",
        "ai_data_access": "project_only"
    },
    "user": {
        "see_company_list": False,
        "delete_company": False,
        "see_projects": "assigned_only",
        "create_project": False,
        "delete_project": False,
        "add_users": False,
        "promote_to_team_lead": False,
        "assign_tasks": False,
        "reassign_tasks": False,
        "create_tasks": "self_only",
        "update_tasks": "own_tasks",
        "delete_tasks": "own_tasks",
        "view_workload": "self_only",
        "ai_data_access": "personal_only"
    }
}

# ============ DATABASE MANAGER WITH STRICT PERMISSIONS ============
class StrictDatabaseManager:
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
            conn = StrictDatabaseManager.get_connection()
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
                if bcrypt.checkpw(password.encode('utf-8'), user['password_hash'].encode('utf-8')):
                    cur.execute("""
                        UPDATE users 
                        SET last_login = NOW(), login_count = login_count + 1,
                            updated_at = NOW()
                        WHERE id = %s
                    """, (user['id'],))
                    conn.commit()
                    cur.close()
                    conn.close()
                    # Remove password hash from return
                    if 'password_hash' in user:
                        del user['password_hash']
                    return user
            cur.close()
            conn.close()
            return None
        except Exception as e:
            logger.error(f"Login error: {e}")
            return None
    
    @staticmethod
    def create_session(user_id: str, ip_address: str, user_agent: str) -> str:
        try:
            conn = StrictDatabaseManager.get_connection()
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
            return token
        except Exception as e:
            logger.error(f"Session creation error: {e}")
            return ""
    
    @staticmethod
    def verify_session(session_token: str) -> Optional[Dict]:
        try:
            conn = StrictDatabaseManager.get_connection()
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
    def logout_session(session_token: str):
        try:
            conn = StrictDatabaseManager.get_connection()
            cur = conn.cursor()
            cur.execute("""
                UPDATE user_sessions 
                SET is_active = FALSE 
                WHERE session_token = %s
            """, (session_token,))
            conn.commit()
            cur.close()
            conn.close()
            return True
        except Exception as e:
            logger.error(f"Logout error: {e}")
            return False
    
    # ============ STRICT PROJECT PERMISSIONS ============
    @staticmethod
    def get_user_projects(user_id: str, user_role: str, tenant_id: str) -> List[Dict]:
        try:
            conn = StrictDatabaseManager.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            
            if user_role == 'super_admin':
                cur.execute("""
                    SELECT t.id, t.name, t.domain, t.created_at,
                           COUNT(DISTINCT u.id) as user_count,
                           COUNT(DISTINCT p.id) as project_count
                    FROM tenants t
                    LEFT JOIN users u ON t.id = u.tenant_id AND u.is_active = TRUE
                    LEFT JOIN projects p ON t.id = p.tenant_id AND p.is_active = TRUE
                    WHERE t.is_active = TRUE
                    GROUP BY t.id, t.name, t.domain, t.created_at
                    ORDER BY t.name;
                """)
            elif user_role == 'tenant_admin':
                cur.execute("""
                    SELECT p.id, p.name, p.description, p.color, p.status,
                           p.created_at, p.start_date, p.end_date, p.tags,
                           u.full_name as created_by_name,
                           COUNT(DISTINCT pm.user_id) as team_size,
                           COUNT(tk.id) as task_count,
                           COUNT(CASE WHEN tk.status = 'completed' THEN tk.id END) as completed_count,
                           COUNT(CASE WHEN tk.due_date < CURRENT_DATE AND tk.status != 'completed' THEN tk.id END) as overdue_count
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
                # Team lead and user can only see assigned projects
                cur.execute("""
                    SELECT DISTINCT p.id, p.name, p.description, p.color, p.status,
                           p.created_at, p.start_date, p.end_date, p.tags,
                           u.full_name as created_by_name,
                           COUNT(DISTINCT pm2.user_id) as team_size,
                           COUNT(tk.id) as task_count,
                           COUNT(CASE WHEN tk.status = 'completed' THEN tk.id END) as completed_count,
                           COUNT(CASE WHEN tk.due_date < CURRENT_DATE AND tk.status != 'completed' THEN tk.id END) as overdue_count,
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
            return projects
        except Exception as e:
            logger.error(f"Error getting projects: {e}")
            traceback.print_exc()
            return []
    
    # ============ STRICT TASK PERMISSIONS ============
    @staticmethod
    def get_accessible_tasks(user_id: str, user_role: str, tenant_id: str, project_id: Optional[str] = None, filters: Dict = None) -> List[Dict]:
        try:
            conn = StrictDatabaseManager.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            
            # Base query with JOINs
            base_query = """
                SELECT tk.*, 
                       p.name as project_name, 
                       p.color as project_color,
                       u_assignee.full_name as assignee_name,
                       u_creator.full_name as creator_name,
                       CASE 
                           WHEN tk.due_date < CURRENT_DATE AND tk.status != 'completed' THEN 'overdue'
                           ELSE tk.status::text
                       END as display_status
                FROM tasks tk
                JOIN projects p ON tk.project_id = p.id
                LEFT JOIN users u_assignee ON tk.assignee_id = u_assignee.id
                LEFT JOIN users u_creator ON tk.created_by = u_creator.id
                WHERE p.is_active = TRUE
            """
            
            params = []
            
            # Strict role-based filtering
            if user_role == 'super_admin':
                # Super admin shouldn't see tasks at all
                return []
            elif user_role == 'tenant_admin':
                base_query += " AND p.tenant_id = %s"
                params.append(tenant_id)
            elif user_role == 'team_lead':
                base_query += """
                    AND p.id IN (
                        SELECT project_id FROM project_members 
                        WHERE user_id = %s AND project_role IN ('team_lead', 'owner')
                    )
                """
                params.append(user_id)
            else:  # Regular user
                base_query += """
                    AND (tk.assignee_id = %s OR tk.created_by = %s)
                    AND p.id IN (
                        SELECT project_id FROM project_members WHERE user_id = %s
                    )
                """
                params.extend([user_id, user_id, user_id])
            
            if project_id and project_id != 'all':
                base_query += " AND tk.project_id = %s"
                params.append(project_id)
            
            if filters:
                if filters.get('status') and filters['status'] != 'all':
                    if filters['status'] == 'overdue':
                        base_query += " AND tk.due_date < CURRENT_DATE AND tk.status != 'completed'"
                    elif filters['status'] == 'completed':
                        base_query += " AND tk.status = 'completed'"
                    else:
                        base_query += " AND tk.status = %s"
                        params.append(filters['status'])
                
                if filters.get('search'):
                    search_term = f"%{filters['search']}%"
                    base_query += " AND (tk.title ILIKE %s OR tk.description ILIKE %s)"
                    params.extend([search_term, search_term])
            
            base_query += " ORDER BY tk.due_date NULLS LAST, tk.created_at DESC"
            
            if filters and filters.get('limit'):
                base_query += " LIMIT %s"
                params.append(filters['limit'])
            
            cur.execute(base_query, params)
            tasks = cur.fetchall()
            
            cur.close()
            conn.close()
            return tasks
        except Exception as e:
            logger.error(f"Error getting tasks: {e}")
            traceback.print_exc()
            return []
    
    # ============ STRICT TASK CREATION ============
    @staticmethod
    def create_task_strict(task_data: Dict, user_id: str, user_role: str, tenant_id: str) -> Dict:
        try:
            conn = StrictDatabaseManager.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            
            # Verify project exists and user has access
            cur.execute("""
                SELECT p.id, p.tenant_id 
                FROM projects p
                LEFT JOIN project_members pm ON p.id = pm.project_id
                WHERE p.id = %s AND p.is_active = TRUE
                AND (p.tenant_id = %s OR pm.user_id = %s)
            """, (task_data['project_id'], tenant_id, user_id))
            
            project = cur.fetchone()
            if not project:
                return {'success': False, 'error': 'Project not found or access denied'}
            
            # Permission checks
            if user_role == 'user':
                # Users can only assign to themselves
                if task_data.get('assignee_id') != user_id:
                    return {'success': False, 'error': 'You can only create tasks for yourself'}
            
            elif user_role == 'team_lead':
                # Team leads can only assign to project members
                if task_data.get('assignee_id'):
                    cur.execute("""
                        SELECT 1 FROM project_members 
                        WHERE project_id = %s AND user_id = %s
                    """, (task_data['project_id'], task_data['assignee_id']))
                    if not cur.fetchone():
                        return {'success': False, 'error': 'Can only assign to project members'}
            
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
                'tags': task_data.get('tags', [])
            }
            
            cur.execute("""
                INSERT INTO tasks 
                (id, project_id, title, description, assignee_id, created_by, 
                 due_date, priority, status, estimated_hours, tags)
                VALUES (%(id)s, %(project_id)s, %(title)s, %(description)s, 
                        %(assignee_id)s, %(created_by)s, %(due_date)s, 
                        %(priority)s, %(status)s, %(estimated_hours)s, %(tags)s)
                RETURNING id;
            """, task_values)
            
            new_task_id = cur.fetchone()['id']
            
            conn.commit()
            cur.close()
            conn.close()
            
            logger.info(f"Task created: {new_task_id} by user {user_id}")
            return {'success': True, 'task_id': new_task_id, 'message': 'Task created successfully'}
            
        except Exception as e:
            logger.error(f"Error creating task: {e}")
            traceback.print_exc()
            if 'conn' in locals():
                conn.rollback()
            return {'success': False, 'error': str(e)}
    
    # ============ STRICT TASK UPDATE ============
    @staticmethod
    def update_task_strict(task_id: str, updates: Dict, user_id: str, user_role: str, tenant_id: str) -> Dict:
        try:
            conn = StrictDatabaseManager.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            
            # Get task with permissions check
            cur.execute("""
                SELECT t.*, p.tenant_id, p.id as project_id,
                       t.created_by = %s as is_creator,
                       t.assignee_id = %s as is_assignee,
                       pm.project_role
                FROM tasks t
                JOIN projects p ON t.project_id = p.id
                LEFT JOIN project_members pm ON p.id = pm.project_id AND pm.user_id = %s
                WHERE t.id = %s
            """, (user_id, user_id, user_id, task_id))
            
            task = cur.fetchone()
            if not task:
                return {'success': False, 'error': 'Task not found'}
            
            # Permission checks
            if user_role == 'user':
                if not (task['is_creator'] or task['is_assignee']):
                    return {'success': False, 'error': 'You can only update your own tasks'}
            
            elif user_role == 'team_lead':
                if task.get('project_role') not in ['team_lead', 'owner']:
                    return {'success': False, 'error': 'You can only update tasks in projects you lead'}
            
            # Build update query
            allowed_fields = ['title', 'description', 'status', 'priority', 
                            'due_date', 'estimated_hours', 'tags']
            
            update_data = {}
            for field in allowed_fields:
                if field in updates:
                    update_data[field] = updates[field]
            
            # Special handling for status
            if 'status' in update_data and update_data['status'] == 'completed':
                update_data['completed_at'] = datetime.now()
            
            # Team lead and tenant admin can reassign
            if 'assignee_id' in updates and user_role in ['team_lead', 'tenant_admin']:
                update_data['assignee_id'] = updates['assignee_id']
            
            if not update_data:
                return {'success': False, 'error': 'No valid fields to update'}
            
            # Build SQL
            set_clauses = []
            params = []
            for key, value in update_data.items():
                set_clauses.append(f"{key} = %s")
                params.append(value)
            
            set_clauses.append("updated_at = NOW()")
            params.append(task_id)
            
            query = f"UPDATE tasks SET {', '.join(set_clauses)} WHERE id = %s RETURNING id;"
            cur.execute(query, params)
            
            updated = cur.fetchone() is not None
            
            conn.commit()
            cur.close()
            conn.close()
            
            if updated:
                return {'success': True, 'message': 'Task updated successfully'}
            else:
                return {'success': False, 'error': 'Task update failed'}
                
        except Exception as e:
            logger.error(f"Error updating task: {e}")
            traceback.print_exc()
            if 'conn' in locals():
                conn.rollback()
            return {'success': False, 'error': str(e)}
    
    # ============ STRICT TASK DELETION ============
    @staticmethod
    def delete_task_strict(task_id: str, user_id: str, user_role: str, tenant_id: str) -> Dict:
        try:
            conn = StrictDatabaseManager.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            
            # Get task with permissions
            cur.execute("""
                SELECT t.*, p.tenant_id, 
                       t.created_by = %s as is_creator,
                       pm.project_role
                FROM tasks t
                JOIN projects p ON t.project_id = p.id
                LEFT JOIN project_members pm ON p.id = pm.project_id AND pm.user_id = %s
                WHERE t.id = %s
            """, (user_id, user_id, task_id))
            
            task = cur.fetchone()
            if not task:
                return {'success': False, 'error': 'Task not found'}
            
            # Permission checks
            if user_role == 'user':
                if not task['is_creator']:
                    return {'success': False, 'error': 'You can only delete tasks you created'}
            
            elif user_role == 'team_lead':
                if task.get('project_role') not in ['team_lead', 'owner']:
                    return {'success': False, 'error': 'You can only delete tasks in projects you lead'}
            
            # Delete the task
            cur.execute("DELETE FROM tasks WHERE id = %s", (task_id,))
            deleted = cur.rowcount > 0
            
            conn.commit()
            cur.close()
            conn.close()
            
            if deleted:
                return {'success': True, 'message': 'Task deleted successfully'}
            else:
                return {'success': False, 'error': 'Task deletion failed'}
                
        except Exception as e:
            logger.error(f"Error deleting task: {e}")
            traceback.print_exc()
            if 'conn' in locals():
                conn.rollback()
            return {'success': False, 'error': str(e)}
    
    # ============ USER MANAGEMENT ============
    @staticmethod
    def get_tenant_users(tenant_id: str, exclude_self: str = None) -> List[Dict]:
        try:
            conn = StrictDatabaseManager.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            
            if exclude_self:
                cur.execute("""
                    SELECT id, email, full_name, role, department, is_active,
                           created_at, last_login
                    FROM users
                    WHERE tenant_id = %s AND is_active = TRUE AND id != %s
                    ORDER BY full_name;
                """, (tenant_id, exclude_self))
            else:
                cur.execute("""
                    SELECT id, email, full_name, role, department, is_active,
                           created_at, last_login
                    FROM users
                    WHERE tenant_id = %s AND is_active = TRUE
                    ORDER BY full_name;
                """, (tenant_id,))
            
            users = cur.fetchall()
            cur.close()
            conn.close()
            return users
        except Exception as e:
            logger.error(f"Error getting tenant users: {e}")
            traceback.print_exc()
            return []
    
    @staticmethod
    def add_user_to_tenant(tenant_id: str, user_data: Dict, added_by_id: str) -> Dict:
        try:
            conn = StrictDatabaseManager.get_connection()
            cur = conn.cursor()
            
            # Check if email exists
            cur.execute("""
                SELECT 1 FROM users 
                WHERE email = %s AND tenant_id = %s
            """, (user_data['email'], tenant_id))
            
            if cur.fetchone():
                return {'success': False, 'error': 'User with this email already exists'}
            
            user_id = str(uuid.uuid4())
            password_hash = bcrypt.hashpw(
                user_data['password'].encode('utf-8'), 
                bcrypt.gensalt()
            ).decode('utf-8')
            
            cur.execute("""
                INSERT INTO users 
                (id, tenant_id, email, password_hash, full_name, role, department)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id;
            """, (
                user_id, tenant_id, user_data['email'], password_hash,
                user_data['full_name'], user_data.get('role', 'user'),
                user_data.get('department', '')
            ))
            
            conn.commit()
            cur.close()
            conn.close()
            
            return {'success': True, 'user_id': user_id, 'message': 'User added successfully'}
        except Exception as e:
            logger.error(f"Error adding user: {e}")
            traceback.print_exc()
            if 'conn' in locals():
                conn.rollback()
            return {'success': False, 'error': str(e)}
    
    @staticmethod
    def promote_to_team_lead(user_id: str, promoted_by_id: str) -> Dict:
        try:
            conn = StrictDatabaseManager.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            
            # Get promoter's tenant
            cur.execute("SELECT tenant_id FROM users WHERE id = %s", (promoted_by_id,))
            promoter = cur.fetchone()
            
            if not promoter:
                return {'success': False, 'error': 'Promoter not found'}
            
            # Promote user in same tenant
            cur.execute("""
                UPDATE users 
                SET role = 'team_lead', updated_at = NOW()
                WHERE id = %s AND tenant_id = %s
                RETURNING id;
            """, (user_id, promoter['tenant_id']))
            
            promoted = cur.fetchone() is not None
            
            conn.commit()
            cur.close()
            conn.close()
            
            if promoted:
                return {'success': True, 'message': 'User promoted to team lead'}
            else:
                return {'success': False, 'error': 'User not found or cannot be promoted'}
        except Exception as e:
            logger.error(f"Error promoting user: {e}")
            traceback.print_exc()
            if 'conn' in locals():
                conn.rollback()
            return {'success': False, 'error': str(e)}
    
    # ============ PROJECT MANAGEMENT ============
    @staticmethod
    def create_project_strict(project_data: Dict, user_id: str, user_role: str, tenant_id: str) -> Dict:
        try:
            if user_role != 'tenant_admin':
                return {'success': False, 'error': 'Only tenant admins can create projects'}
            
            conn = StrictDatabaseManager.get_connection()
            cur = conn.cursor()
            
            project_id = str(uuid.uuid4())
            
            cur.execute("""
                INSERT INTO projects 
                (id, tenant_id, name, description, color, created_by, 
                 start_date, end_date, tags, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id;
            """, (
                project_id, tenant_id, project_data['name'], 
                project_data.get('description', ''), project_data.get('color', '#4361ee'),
                user_id, project_data.get('start_date'), project_data.get('end_date'),
                project_data.get('tags', []), project_data.get('status', 'active')
            ))
            
            # Add creator as project owner
            cur.execute("""
                INSERT INTO project_members (project_id, user_id, project_role)
                VALUES (%s, %s, 'owner')
            """, (project_id, user_id))
            
            # Add assigned users if any
            for member_id in project_data.get('team_members', []):
                if member_id != user_id:  # Don't add creator twice
                    cur.execute("""
                        INSERT INTO project_members (project_id, user_id, project_role)
                        VALUES (%s, %s, 'member')
                    """, (project_id, member_id))
            
            conn.commit()
            cur.close()
            conn.close()
            
            return {'success': True, 'project_id': project_id, 'message': 'Project created successfully'}
        except Exception as e:
            logger.error(f"Error creating project: {e}")
            traceback.print_exc()
            if 'conn' in locals():
                conn.rollback()
            return {'success': False, 'error': str(e)}
    
    @staticmethod
    def delete_project_strict(project_id: str, user_id: str, user_role: str, tenant_id: str) -> Dict:
        try:
            if user_role != 'tenant_admin':
                return {'success': False, 'error': 'Only tenant admins can delete projects'}
            
            conn = StrictDatabaseManager.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            
            # Verify project belongs to tenant
            cur.execute("""
                SELECT tenant_id FROM projects 
                WHERE id = %s AND is_active = TRUE
            """, (project_id,))
            
            project = cur.fetchone()
            if not project or project['tenant_id'] != tenant_id:
                return {'success': False, 'error': 'Project not found or access denied'}
            
            # Soft delete the project
            cur.execute("""
                UPDATE projects 
                SET is_active = FALSE, updated_at = NOW()
                WHERE id = %s
                RETURNING id;
            """, (project_id,))
            
            deleted = cur.fetchone() is not None
            
            conn.commit()
            cur.close()
            conn.close()
            
            if deleted:
                return {'success': True, 'message': 'Project deleted successfully'}
            else:
                return {'success': False, 'error': 'Project not found'}
        except Exception as e:
            logger.error(f"Error deleting project: {e}")
            traceback.print_exc()
            if 'conn' in locals():
                conn.rollback()
            return {'success': False, 'error': str(e)}
    
    # ============ COMPANY MANAGEMENT (Super Admin only) ============
    @staticmethod
    def get_all_companies() -> List[Dict]:
        try:
            conn = StrictDatabaseManager.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute("""
                SELECT t.*, 
                       COUNT(DISTINCT u.id) as user_count,
                       COUNT(DISTINCT p.id) as project_count,
                       COUNT(DISTINCT tk.id) as task_count
                FROM tenants t
                LEFT JOIN users u ON t.id = u.tenant_id AND u.is_active = TRUE
                LEFT JOIN projects p ON t.id = p.tenant_id AND p.is_active = TRUE
                LEFT JOIN tasks tk ON p.id = tk.project_id
                WHERE t.is_active = TRUE
                GROUP BY t.id
                ORDER BY t.name;
            """)
            companies = cur.fetchall()
            cur.close()
            conn.close()
            return companies
        except Exception as e:
            logger.error(f"Error getting companies: {e}")
            traceback.print_exc()
            return []
    
    @staticmethod
    def delete_company_strict(company_id: str) -> Dict:
        try:
            conn = StrictDatabaseManager.get_connection()
            cur = conn.cursor()
            
            # Soft delete the company
            cur.execute("""
                UPDATE tenants 
                SET is_active = FALSE, updated_at = NOW()
                WHERE id = %s
                RETURNING id;
            """, (company_id,))
            
            deleted = cur.fetchone() is not None
            
            conn.commit()
            cur.close()
            conn.close()
            
            if deleted:
                return {'success': True, 'message': 'Company deleted successfully'}
            else:
                return {'success': False, 'error': 'Company not found'}
        except Exception as e:
            logger.error(f"Error deleting company: {e}")
            traceback.print_exc()
            if 'conn' in locals():
                conn.rollback()
            return {'success': False, 'error': str(e)}
    
    # ============ DASHBOARD STATS ============
    @staticmethod
    def get_dashboard_stats_strict(user_id: str, user_role: str, tenant_id: str) -> Dict:
        try:
            conn = StrictDatabaseManager.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            
            stats = {}
            
            if user_role == 'super_admin':
                cur.execute("""
                    SELECT 
                        COUNT(DISTINCT t.id) as total_companies,
                        COUNT(DISTINCT u.id) as total_users,
                        COUNT(DISTINCT p.id) as total_projects,
                        COUNT(DISTINCT tk.id) as total_tasks
                    FROM tenants t
                    LEFT JOIN users u ON t.id = u.tenant_id AND u.is_active = TRUE
                    LEFT JOIN projects p ON t.id = p.tenant_id AND p.is_active = TRUE
                    LEFT JOIN tasks tk ON p.id = tk.project_id
                    WHERE t.is_active = TRUE;
                """)
                stats = cur.fetchone() or {}
                
            elif user_role == 'tenant_admin':
                # Total users
                cur.execute("""
                    SELECT COUNT(*) as total_users
                    FROM users
                    WHERE tenant_id = %s AND is_active = TRUE;
                """, (tenant_id,))
                stats.update(cur.fetchone() or {})
                
                # Project stats
                cur.execute("""
                    SELECT COUNT(*) as total_projects
                    FROM projects
                    WHERE tenant_id = %s AND is_active = TRUE;
                """, (tenant_id,))
                stats.update(cur.fetchone() or {})
                
                # Task stats
                cur.execute("""
                    SELECT 
                        COUNT(*) as total_tasks,
                        COUNT(CASE WHEN status = 'completed' THEN 1 END) as completed_tasks,
                        COUNT(CASE WHEN status IN ('pending', 'in_progress') THEN 1 END) as pending_tasks,
                        COUNT(CASE WHEN due_date < CURRENT_DATE AND status != 'completed' THEN 1 END) as overdue_tasks
                    FROM tasks tk
                    JOIN projects p ON tk.project_id = p.id
                    WHERE p.tenant_id = %s;
                """, (tenant_id,))
                stats.update(cur.fetchone() or {})
                
            elif user_role == 'team_lead':
                # Projects led by team lead
                cur.execute("""
                    SELECT COUNT(DISTINCT p.id) as total_projects
                    FROM projects p
                    JOIN project_members pm ON p.id = pm.project_id
                    WHERE pm.user_id = %s 
                      AND pm.project_role IN ('team_lead', 'owner')
                      AND p.is_active = TRUE;
                """, (user_id,))
                stats.update(cur.fetchone() or {})
                
                # Task stats for led projects
                cur.execute("""
                    SELECT 
                        COUNT(tk.id) as total_tasks,
                        COUNT(CASE WHEN tk.status = 'completed' THEN 1 END) as completed_tasks,
                        COUNT(CASE WHEN tk.status IN ('pending', 'in_progress') THEN 1 END) as pending_tasks,
                        COUNT(CASE WHEN tk.due_date < CURRENT_DATE AND tk.status != 'completed' THEN 1 END) as overdue_tasks
                    FROM tasks tk
                    JOIN projects p ON tk.project_id = p.id
                    JOIN project_members pm ON p.id = pm.project_id
                    WHERE pm.user_id = %s 
                      AND pm.project_role IN ('team_lead', 'owner')
                      AND p.is_active = TRUE;
                """, (user_id,))
                stats.update(cur.fetchone() or {})
                
            else:  # Regular user
                # Assigned projects count
                cur.execute("""
                    SELECT COUNT(DISTINCT p.id) as total_projects
                    FROM project_members pm
                    JOIN projects p ON pm.project_id = p.id
                    WHERE pm.user_id = %s AND p.is_active = TRUE;
                """, (user_id,))
                stats.update(cur.fetchone() or {})
                
                # Task stats for user
                cur.execute("""
                    SELECT 
                        COUNT(*) as total_tasks,
                        COUNT(CASE WHEN status = 'completed' THEN 1 END) as completed_tasks,
                        COUNT(CASE WHEN status IN ('pending', 'in_progress') THEN 1 END) as pending_tasks,
                        COUNT(CASE WHEN due_date < CURRENT_DATE AND status != 'completed' THEN 1 END) as overdue_tasks
                    FROM tasks
                    WHERE assignee_id = %s OR created_by = %s;
                """, (user_id, user_id))
                stats.update(cur.fetchone() or {})
            
            cur.close()
            conn.close()
            return stats
        except Exception as e:
            logger.error(f"Error getting dashboard stats: {e}")
            traceback.print_exc()
            return {}
    
    # ============ AI CHAT FUNCTIONALITY ============
    @staticmethod
    def save_ai_chat(user_id: str, tenant_id: str, message: str, response: str, success: bool = True, error: str = None):
        try:
            conn = StrictDatabaseManager.get_connection()
            cur = conn.cursor()
            
            cur.execute("""
                INSERT INTO ai_chat_history 
                (user_id, tenant_id, message, response, success, error_message)
                VALUES (%s, %s, %s, %s, %s, %s)
            """, (user_id, tenant_id, message, response, success, error))
            
            conn.commit()
            cur.close()
            conn.close()
            return True
        except Exception as e:
            logger.error(f"Error saving AI chat: {e}")
            return False

# Initialize strict database manager
strict_db = StrictDatabaseManager()

# ============ AUTHENTICATION DECORATORS ============
class User:
    def __init__(self, data):
        self.id = data.get('id')
        self.email = data.get('email')
        self.full_name = data.get('full_name')
        self.role = data.get('role')
        self.tenant_id = data.get('tenant_id')
        self.tenant_name = data.get('tenant_name')
        self.department = data.get('department')
        self.settings = data.get('settings')

def require_auth(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        session_token = session.get('session_token')
        if not session_token:
            if request.path.startswith('/api/'):
                return jsonify({'success': False, 'error': 'Authentication required'}), 401
            return redirect(url_for('login'))
        
        user = StrictDatabaseManager.verify_session(session_token)
        if not user:
            session.clear()
            if request.path.startswith('/api/'):
                return jsonify({'success': False, 'error': 'Invalid or expired session'}), 401
            return redirect(url_for('login'))
        
        # Attach user to request
        request.user = User(user)
        return f(*args, **kwargs)
    return decorated_function

def require_role(*allowed_roles):
    def decorator(f):
        @wraps(f)
        @require_auth
        def decorated_function(*args, **kwargs):
            if request.user.role not in allowed_roles:
                if request.path.startswith('/api/'):
                    return jsonify({'success': False, 'error': 'Insufficient permissions'}), 403
                return render_template('error.html', error="Access forbidden", error_code="403"), 403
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
        
        user = StrictDatabaseManager.verify_user(email, password)
        if not user:
            return render_template('login.html', error="Invalid credentials or account inactive")
        
        session_token = StrictDatabaseManager.create_session(
            user['id'], 
            request.remote_addr, 
            request.headers.get('User-Agent', '')
        )
        
        if session_token:
            session['session_token'] = session_token
            session['user_id'] = user['id']
            session.permanent = True
            return redirect(url_for('dashboard'))
        else:
            return render_template('login.html', error="Failed to create session")
            
    except Exception as e:
        logger.error(f"Login error: {e}")
        return render_template('login.html', error="An error occurred during login")

@app.route('/logout')
def logout():
    session_token = session.get('session_token')
    if session_token:
        StrictDatabaseManager.logout_session(session_token)
    
    session.clear()
    return redirect(url_for('login'))

@app.route('/dashboard')
@require_auth
def dashboard():
    user = request.user
    
    if user.role == 'super_admin':
        companies = StrictDatabaseManager.get_all_companies()
        return render_template('super_admin_dashboard.html', user=user.__dict__, companies=companies)
    else:
        dashboard_stats = StrictDatabaseManager.get_dashboard_stats_strict(
            user.id, user.role, user.tenant_id
        )
        projects = StrictDatabaseManager.get_user_projects(
            user.id, user.role, user.tenant_id
        )
        
        return render_template('dashboard.html',
                             user=user.__dict__,
                             projects=projects[:8],
                             stats=dashboard_stats)

# ============ API ENDPOINTS ============
@app.route('/api/dashboard/stats', methods=['GET'])
@require_auth
def get_dashboard_stats_api():
    try:
        user = request.user
        stats = StrictDatabaseManager.get_dashboard_stats_strict(
            user.id, user.role, user.tenant_id
        )
        return jsonify({
            'success': True,
            'stats': stats
        })
    except Exception as e:
        logger.error(f"Dashboard stats API error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/projects', methods=['GET'])
@require_auth
def get_projects_api():
    try:
        user = request.user
        projects = StrictDatabaseManager.get_user_projects(
            user.id, user.role, user.tenant_id
        )
        return jsonify({
            'success': True,
            'projects': projects
        })
    except Exception as e:
        logger.error(f"Projects API error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/users', methods=['GET'])
@require_auth
def get_users_api():
    try:
        user = request.user
        
        if user.role == 'super_admin':
            return jsonify({'success': False, 'error': 'Super admin cannot access users'}), 403
        
        users = StrictDatabaseManager.get_tenant_users(user.tenant_id, exclude_self=user.id)
        return jsonify({
            'success': True,
            'users': users
        })
    except Exception as e:
        logger.error(f"Users API error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/tasks', methods=['GET'])
@require_auth
def get_tasks_api():
    try:
        user = request.user
        filters = {}
        
        project_id = request.args.get('project_id')
        status = request.args.get('status')
        search = request.args.get('search')
        limit = request.args.get('limit', type=int)
        
        if project_id and project_id != 'all':
            filters['project_id'] = project_id
        if status and status != 'all':
            filters['status'] = status
        if search:
            filters['search'] = search
        if limit:
            filters['limit'] = limit
        
        tasks = StrictDatabaseManager.get_accessible_tasks(
            user.id, user.role, user.tenant_id,
            project_id=filters.get('project_id'),
            filters=filters
        )
        return jsonify({
            'success': True,
            'tasks': tasks,
            'count': len(tasks)
        })
    except Exception as e:
        logger.error(f"Tasks API error: {e}")
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/tasks', methods=['POST'])
@require_auth
def create_task_api():
    try:
        user = request.user
        data = request.json
        
        if not data or not data.get('title') or not data.get('project_id'):
            return jsonify({'success': False, 'error': 'Title and project are required'}), 400
        
        # Convert tags string to list if provided as string
        if 'tags' in data and isinstance(data['tags'],str):
            data['tags'] = [tag.strip() for tag in data['tags'].split(',') if tag.strip()]
        
        result = StrictDatabaseManager.create_task_strict(
            data, user.id, user.role, user.tenant_id
        )
        
        if result['success']:
            return jsonify(result)
        else:
            return jsonify(result), 400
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
        
        # Convert tags string to list if provided as string
        if 'tags' in data and isinstance(data['tags'],str):
            data['tags'] = [tag.strip() for tag in data['tags'].split(',') if tag.strip()]
        
        result = StrictDatabaseManager.update_task_strict(
            task_id, data, user.id, user.role, user.tenant_id
        )
        
        if result['success']:
            return jsonify(result)
        else:
            return jsonify(result), 400
    except Exception as e:
        logger.error(f"Update task API error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/tasks/<task_id>', methods=['DELETE'])
@require_auth
def delete_task_api(task_id):
    try:
        user = request.user
        result = StrictDatabaseManager.delete_task_strict(
            task_id, user.id, user.role, user.tenant_id
        )
        
        if result['success']:
            return jsonify(result)
        else:
            return jsonify(result), 400
    except Exception as e:
        logger.error(f"Delete task API error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

# ============ PROJECT MANAGEMENT API ============
@app.route('/api/projects', methods=['POST'])
@require_auth
@require_role('tenant_admin')
def create_project_api():
    try:
        user = request.user
        data = request.json
        
        if not data or not data.get('name'):
            return jsonify({'success': False, 'error': 'Project name is required'}), 400
        
        # Convert tags string to list if provided as string
        if 'tags' in data and isinstance(data['tags'],str):
            data['tags'] = [tag.strip() for tag in data['tags'].split(',') if tag.strip()]
        
        result = StrictDatabaseManager.create_project_strict(
            data, user.id, user.role, user.tenant_id
        )
        
        if result['success']:
            return jsonify(result)
        else:
            return jsonify(result), 400
    except Exception as e:
        logger.error(f"Create project API error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/projects/<project_id>', methods=['DELETE'])
@require_auth
@require_role('tenant_admin')
def delete_project_api(project_id):
    try:
        user = request.user
        result = StrictDatabaseManager.delete_project_strict(
            project_id, user.id, user.role, user.tenant_id
        )
        
        if result['success']:
            return jsonify(result)
        else:
            return jsonify(result), 400
    except Exception as e:
        logger.error(f"Delete project API error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

# ============ USER MANAGEMENT API ============
@app.route('/api/tenant/users', methods=['POST'])
@require_auth
@require_role('tenant_admin')
def add_user_api():
    try:
        user = request.user
        data = request.json
        
        if not data or not data.get('email') or not data.get('password') or not data.get('full_name'):
            return jsonify({'success': False, 'error': 'Email, password, and full name are required'}), 400
        
        result = StrictDatabaseManager.add_user_to_tenant(
            user.tenant_id, data, user.id
        )
        
        if result['success']:
            return jsonify(result)
        else:
            return jsonify(result), 400
    except Exception as e:
        logger.error(f"Add user API error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/users/<user_id>/promote', methods=['PUT'])
@require_auth
@require_role('tenant_admin')
def promote_user_api(user_id):
    try:
        user = request.user
        result = StrictDatabaseManager.promote_to_team_lead(user_id, user.id)
        
        if result['success']:
            return jsonify(result)
        else:
            return jsonify(result), 400
    except Exception as e:
        logger.error(f"Promote user API error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

# ============ COMPANY MANAGEMENT API (Super Admin only) ============
@app.route('/api/companies', methods=['GET'])
@require_auth
@require_role('super_admin')
def get_companies_api():
    try:
        companies = StrictDatabaseManager.get_all_companies()
        return jsonify({
            'success': True,
            'companies': companies
        })
    except Exception as e:
        logger.error(f"Companies API error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/companies/<company_id>', methods=['DELETE'])
@require_auth
@require_role('super_admin')
def delete_company_api(company_id):
    try:
        result = StrictDatabaseManager.delete_company_strict(company_id)
        
        if result['success']:
            return jsonify(result)
        else:
            return jsonify(result), 400
    except Exception as e:
        logger.error(f"Delete company API error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

# ============ AI CHAT API ============
@app.route('/api/ai/chat', methods=['POST'])
@require_auth
def ai_chat_api():
    try:
        user = request.user
        data = request.json
        
        if not data or not data.get('message'):
            return jsonify({'success': False, 'error': 'Message is required'}), 400
        
        message = data['message'].strip()
        
        if not groq_client:
            error_msg = "AI service is currently unavailable"
            StrictDatabaseManager.save_ai_chat(
                user.id, user.tenant_id, message, error_msg, False, "Groq client not initialized"
            )
            return jsonify({'success': False, 'error': error_msg}), 503
        
        try:
            # Create AI prompt
            prompt = f"""You are an AI assistant for a task management system.
            User: {user.full_name}
            Role: {user.role}
            Company: {user.tenant_name}
            
            User's message: {message}
            
            Please provide a helpful response related to task management, project coordination, or system usage.
            Keep your response concise and practical."""
            
            # Call Groq API
            response = groq_client.chat.completions.create(
                model="llama3-8b-8192",
                messages=[
                    {"role": "system", "content": "You are a helpful assistant for a task management system."},
                    {"role": "user", "content": prompt}
                ],
                max_tokens=500,
                temperature=0.7,
            )
            
            ai_response = response.choices[0].message.content
            
            # Save to database
            StrictDatabaseManager.save_ai_chat(
                user.id, user.tenant_id, message, ai_response, True
            )
            
            return jsonify({
                'success': True,
                'response': ai_response
            })
            
        except Exception as ai_error:
            error_msg = f"AI processing error: {str(ai_error)}"
            logger.error(f"AI chat error: {ai_error}")
            StrictDatabaseManager.save_ai_chat(
                user.id, user.tenant_id, message, error_msg, False, str(ai_error)
            )
            return jsonify({'success': False, 'error': 'Failed to process AI request'}), 500
            
    except Exception as e:
        logger.error(f"AI chat API error: {e}")
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500

# ============ HELPER FUNCTIONS ============
def get_current_user():
    session_token = session.get('session_token')
    if session_token:
        user_data = StrictDatabaseManager.verify_session(session_token)
        if user_data:
            return User(user_data)
    return None

# ============ ERROR HANDLERS ============
@app.errorhandler(404)
def not_found_error(error):
    if request.path.startswith('/api/'):
        return jsonify({'success': False, 'error': 'Endpoint not found'}), 404
    return render_template('error.html', error="Page not found", error_title="404 Not Found"), 404

@app.errorhandler(500)
def internal_error(error):
    logger.error(f"500 error: {error}")
    if request.path.startswith('/api/'):
        return jsonify({'success': False, 'error': 'Internal server error'}), 500
    return render_template('error.html', error="Internal server error", error_title="500 Server Error"), 500

@app.errorhandler(401)
def unauthorized_error(error):
    if request.path.startswith('/api/'):
        return jsonify({'success': False, 'error': 'Authentication required'}), 401
    return redirect(url_for('login'))

@app.errorhandler(403)
def forbidden_error(error):
    if request.path.startswith('/api/'):
        return jsonify({'success': False, 'error': 'Insufficient permissions'}), 403
    return render_template('error.html', error="Access forbidden", error_title="403 Forbidden"), 403

# ============ MAIN ============
if __name__ == '__main__':
    print("\n" + "="*60)
    print("🚀 STRICT ROLE-BASED AI TASK MANAGER")
    print("="*60)
    print(f"🌐 Server: http://localhost:5000")
    print(f"🔐 STRICT RBAC ROLES:")
    print(f"   - Super Admin: View/Delete companies only")
    print(f"   - Tenant Admin: Full company control")
    print(f"   - Team Lead: Project-specific management")
    print(f"   - User: Self-task management only")
    print("="*60)
    
    if not os.getenv("DATABASE_URL"):
        print("❌ Error: DATABASE_URL not set in .env file")
        print("   Please run: python setup.py first")
        exit(1)
    
    try:
        conn = StrictDatabaseManager.get_connection()
        cur = conn.cursor()
        cur.execute("SELECT EXISTS(SELECT 1 FROM tenants LIMIT 1);")
        has_data = cur.fetchone()[0]
        cur.close()
        conn.close()
        
        if not has_data:
            print("⚠️  Database appears empty. Run: python setup.py")
        else:
            print("✅ Database connection successful")
    except Exception as e:
        print(f"❌ Database connection error: {e}")
        print("   Please check your DATABASE_URL in .env file")
        exit(1)
    
    if not groq_client:
        print("⚠️  Groq AI client not initialized. AI features will be disabled.")
        print("   Set GROQ_API_KEY in .env file to enable AI features")
    
    print("\n✅ All checks passed!")
    print("🚀 Starting server...")
    print("="*60)
    
    # Get port from environment or default to 5000
    port = int(os.environ.get('PORT', 5000))
    app.run(debug=True, host='0.0.0.0', port=port)