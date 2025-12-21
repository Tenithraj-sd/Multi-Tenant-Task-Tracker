#!/usr/bin/env python3
"""
Smart AI Task Manager - Enhanced Role-Based Multi-tenant System
Professional task tracker with strict role-based access control + Multi-turn AI assistant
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
app.secret_key = os.getenv('FLASK_APP_SECRET_KEY', 'dev-secret-key-2025')
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=7)

# Disable email-related config
EMAIL_SENDER = None
EMAIL_PASSWORD = None
SMTP_SERVER = None
SMTP_PORT = None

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

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://user:pass@localhost/taskdb")

# Initialize Groq client
groq_client = None
groq_model = "llama-3.1-8b-instant"

if os.getenv("GROQ_API_KEY"):
    try:
        groq_client = Groq(api_key=os.getenv("GROQ_API_KEY"))
        logger.info("✅ Groq AI client initialized")
    except Exception as e:
        logger.error(f"❌ Groq init failed: {e}")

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

# ============ AI MANAGER (Multi-turn, Stateful) ============
class StatefulAIManager:
    def __init__(self, groq_client):
        self.client = groq_client
        self.model = groq_model

    def generate_response(self, user_message: str, user_data: Dict, chat_history: List[Dict], projects: List[Dict], tasks: List[Dict], pending_action: Optional[Dict] = None) -> Dict:
        try:
            # Build context
            today = datetime.now().strftime('%A, %B %d, %Y')
            role = user_data['role']
            tenant_name = user_data['tenant_name']
            full_name = user_data['full_name']

            # Summarize available projects & tasks (truncate for token efficiency)
            proj_list = "\n".join([f"- {p['name']} (ID: {p['id'][:6]}, Status: {p['status']})" for p in projects[:5]]) or "None"
            task_list = "\n".join([
                f"- #{t['id'][:6]}: {t['title']} | Status: {t['status']} | Project: {t.get('project_name', '—')} | Due: {t.get('due_date', '—')}"
                for t in tasks[:5]
            ]) or "None"

            # Format chat history for prompt
            history_text = ""
            for msg in chat_history[-6:]:  # last 3 exchanges
                sender = "User" if msg['role'] == 'user' else "TaskGenius"
                history_text += f"{sender}: {msg['content']}\n"

            # Construct system prompt — multi-turn, state-aware
            system_prompt = f"""You are TaskGenius, a helpful, proactive, and security-aware AI assistant for a role-based task management system.

# USER CONTEXT
- Name: {full_name}
- Role: {role}
- Tenant: {tenant_name}
- Today: {today}

# AVAILABLE PROJECTS (first 5):
{proj_list}

# RECENT TASKS (first 5):
{task_list}

# ROLE LIMITATIONS (STRICT):
- super_admin: Can only list/delete companies. NO project/task access.
- tenant_admin: Full access to all projects/users in their tenant.
- team_lead: Only access to projects they lead; can manage tasks within those.
- user: Only own tasks and assigned projects.

# GOAL
Help the user complete actions with minimal friction, but NEVER violate permissions.
If information is missing, ASK one clear follow-up question — don’t assume.
Maintain conversation context. Be friendly, professional, and concise.

# CHAT HISTORY (last few turns):
{history_text or "No prior messages."}

# RESPONSE FORMAT (MANDATORY JSON)
{{
  "response": "Your natural-language reply to the user.",
  "type": "question|action|info|error",
  "action": "none|create_task|complete_task|delete_task|list_tasks|update_task",
  "data_needed": ["field1", "field2"], // if type == 'question'
  "parameters": {{...}}, // collected data (e.g., {{ "title": "X", "project_id": "Y" }})
  "allowed": true|false,
  "reason": "If disallowed, explain why (e.g., 'Users cannot assign tasks to others')."
}}

# EXAMPLES (multi-turn):
User: "add a task"
→ {{
  "response": "Sure! What should the task title be?",
  "type": "question",
  "data_needed": ["title"],
  "parameters": {{}},
  "allowed": true
}}

User: "Review the homepage"
→ (after title collected)
{{
  "response": "Got it: 'Review the homepage'. Which project should it belong to?",
  "type": "question",
  "data_needed": ["project_id"],
  "parameters": {{"title": "Review the homepage"}},
  "allowed": true
}}

User: "The TechCorp Website project"
→ {{
  "response": "✅ Task 'Review the homepage' created in 'TechCorp Website'!",
  "type": "action",
  "action": "create_task",
  "parameters": {{"title": "Review the homepage", "project_id": "proj_abc"}},
  "allowed": true
}}

User: "complete task"
→ {{
  "response": "Which task would you like to mark as completed? You can say 'task 3', '#xyz', or the title.",
  "type": "question",
  "data_needed": ["task_identifier"],
  "parameters": {{}},
  "allowed": true
}}

User: "make John a team lead"
→ {{
  "response": "❌ I can't promote users — only tenant admins can do that via the user management panel.",
  "type": "error",
  "allowed": false,
  "reason": "Insufficient permissions"
}}
"""

            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_message}
            ]

            if not self.client:
                return {
                    "response": "⚠️ AI is disabled. Set GROQ_API_KEY to enable smart assistance.",
                    "type": "info",
                    "allowed": False
                }

            response = self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                temperature=0.4,
                max_tokens=500,
                response_format={"type": "json_object"}
            )
            content = response.choices[0].message.content
            try:
                parsed = json.loads(content)
                # Ensure required keys
                for k in ['response', 'type', 'allowed']:
                    if k not in parsed:
                        raise ValueError(f"Missing key: {k}")
                return parsed
            except (json.JSONDecodeError, ValueError, KeyError) as e:
                logger.warning(f"AI returned invalid JSON: {content} | Error: {e}")
                return {
                    "response": "I had trouble processing that. Could you rephrase? Try: “add task [title]”, “complete task [number]”, or “show overdue”.",
                    "type": "error",
                    "allowed": True
                }

        except Exception as e:
            logger.error(f"AI generation error: {e}")
            return {
                "response": "⚠️ Sorry, I’m having trouble right now. Try again or use the UI.",
                "type": "error",
                "allowed": True
            }

ai_manager = StatefulAIManager(groq_client) if groq_client else None

# ============ DATABASE HELPER ============
# (Unchanged from your original — kept for completeness)
class DB:
    @staticmethod
    def get_conn():
        return psycopg2.connect(DATABASE_URL, sslmode='require')

    @staticmethod
    def verify_user(email: str, password: str) -> Optional[Dict]:
        try:
            conn = DB.get_conn()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute("""
                SELECT u.id, u.email, u.full_name, u.role, u.tenant_id, u.password_hash,
                       u.is_active, t.name as tenant_name
                FROM users u
                JOIN tenants t ON u.tenant_id = t.id
                WHERE u.email = %s AND u.is_active = TRUE AND t.is_active = TRUE
            """, (email,))
            row = cur.fetchone()
            if not row or not row['password_hash']:
                return None
            if bcrypt.checkpw(password.encode(), row['password_hash'].encode()):
                del row['password_hash']
                return dict(row)
            return None
        except Exception as e:
            logger.error(f"Login error: {e}")
            return None

    @staticmethod
    def create_session(user_id: str) -> str:
        try:
            conn = DB.get_conn()
            cur = conn.cursor()
            token = str(uuid.uuid4())
            cur.execute("""
                INSERT INTO user_sessions (user_id, session_token, expires_at)
                VALUES (%s, %s, NOW() + INTERVAL '24 hours')
                RETURNING session_token
            """, (user_id, token))
            conn.commit()
            return token
        except Exception as e:
            logger.error(f"Session error: {e}")
            return ""

    @staticmethod
    def verify_session(token: str) -> Optional[Dict]:
        try:
            conn = DB.get_conn()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute("""
                SELECT u.id, u.email, u.full_name, u.role, u.tenant_id, u.department,
                       t.name as tenant_name
                FROM user_sessions s
                JOIN users u ON s.user_id = u.id
                JOIN tenants t ON u.tenant_id = t.id
                WHERE s.session_token = %s AND s.expires_at > NOW()
                  AND u.is_active AND t.is_active
            """, (token,))
            return dict(cur.fetchone()) if cur.rowcount else None
        except Exception as e:
            logger.error(f"Session verify error: {e}")
            return None

    @staticmethod
    def get_projects(user_id: str, role: str, tenant_id: str) -> List[Dict]:
        conn = DB.get_conn()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        if role == 'tenant_admin':
            cur.execute("""
                SELECT id, name, description, status, color,
                       (SELECT COUNT(*) FROM tasks WHERE project_id = p.id) as task_count,
                       (SELECT COUNT(*) FROM project_members WHERE project_id = p.id) as team_size
                FROM projects p WHERE tenant_id = %s AND is_active = TRUE
            """, (tenant_id,))
        elif role in ['team_lead', 'user']:
            cur.execute("""
                SELECT DISTINCT p.id, p.name, p.description, p.status, p.color,
                       (SELECT COUNT(*) FROM tasks WHERE project_id = p.id) as task_count,
                       (SELECT COUNT(*) FROM project_members WHERE project_id = p.id) as team_size
                FROM project_members pm
                JOIN projects p ON pm.project_id = p.id
                WHERE pm.user_id = %s AND p.is_active = TRUE
            """, (user_id,))
        else:
            return []
        return [dict(r) for r in cur.fetchall()]

    @staticmethod
    def get_tasks(user_id: str, role: str, tenant_id: str, project_id: Optional[str] = None) -> List[Dict]:
        conn = DB.get_conn()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        base = """
            SELECT t.id, t.title, t.description, t.status, t.priority, t.due_date,
                   t.created_by, t.assignee_id, t.project_id,
                   p.name as project_name,
                   u1.full_name as creator_name,
                   u2.full_name as assignee_name
            FROM tasks t
            JOIN projects p ON t.project_id = p.id
            LEFT JOIN users u1 ON t.created_by = u1.id
            LEFT JOIN users u2 ON t.assignee_id = u2.id
            WHERE p.is_active = TRUE
        """
        params = []
        if role == 'tenant_admin':
            base += " AND p.tenant_id = %s"
            params.append(tenant_id)
        elif role == 'team_lead':
            base += """
                AND p.id IN (
                    SELECT project_id FROM project_members 
                    WHERE user_id = %s AND project_role IN ('team_lead', 'owner')
                )
            """
            params.append(user_id)
        elif role == 'user':
            base += " AND (t.assignee_id = %s OR t.created_by = %s)"
            params.extend([user_id, user_id])
        else:
            return []

        if project_id:
            base += " AND t.project_id = %s"
            params.append(project_id)

        cur.execute(base, params)
        return [dict(r) for r in cur.fetchall()]

    @staticmethod
    def create_task(data: Dict, user_id: str, role: str, tenant_id: str) -> Dict:
        try:
            conn = DB.get_conn()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute("SELECT id, tenant_id FROM projects WHERE id = %s AND is_active = TRUE", (data['project_id'],))
            proj = cur.fetchone()
            if not proj or proj['tenant_id'] != tenant_id:
                return {'success': False, 'error': 'Project not found or access denied'}

            assignee = data.get('assignee_id', user_id)
            if role == 'user' and assignee != user_id:
                return {'success': False, 'error': 'Users can only assign tasks to themselves'}
            if role == 'team_lead':
                cur.execute("SELECT 1 FROM project_members WHERE project_id = %s AND user_id = %s", (data['project_id'], assignee))
                if not cur.fetchone():
                    return {'success': False, 'error': 'Can only assign to project members'}

            task_id = str(uuid.uuid4())
            cur.execute("""
                INSERT INTO tasks (id, project_id, title, description, assignee_id, created_by,
                                   due_date, priority, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
            """, (
                task_id, data['project_id'], data['title'], data.get('description', ''),
                assignee, user_id,
                data.get('due_date'), data.get('priority', 'medium'), data.get('status', 'pending')
            ))
            conn.commit()
            return {'success': True, 'task_id': task_id, 'task': {'id': task_id, 'title': data['title']}}
        except Exception as e:
            logger.error(f"Create task DB error: {e}")
            return {'success': False, 'error': str(e)}

    @staticmethod
    def update_task(task_id: str, updates: Dict, user_id: str, role: str, tenant_id: str) -> Dict:
        try:
            conn = DB.get_conn()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute("""
                SELECT t.*, p.tenant_id, pm.project_role,
                       (t.created_by = %s) as is_creator,
                       (t.assignee_id = %s) as is_assignee
                FROM tasks t
                JOIN projects p ON t.project_id = p.id
                LEFT JOIN project_members pm ON p.id = pm.project_id AND pm.user_id = %s
                WHERE t.id = %s
            """, (user_id, user_id, user_id, task_id))
            task = cur.fetchone()
            if not task:
                return {'success': False, 'error': 'Task not found'}

            if role == 'user' and not (task['is_creator'] or task['is_assignee']):
                return {'success': False, 'error': 'You can only update tasks you created or own'}
            if role == 'team_lead' and task.get('project_role') not in ['team_lead', 'owner']:
                return {'success': False, 'error': 'You can only update tasks in projects you lead'}

            allowed = {'title', 'description', 'status', 'priority', 'due_date'}
            if role in ['tenant_admin', 'team_lead']:
                allowed.add('assignee_id')

            update_fields = []
            params = []
            for k, v in updates.items():
                if k in allowed:
                    update_fields.append(f"{k} = %s")
                    params.append(v)
                    if k == 'status' and v == 'completed':
                        update_fields.append("completed_at = NOW()")
            if not update_fields:
                return {'success': False, 'error': 'No updatable fields'}

            params.append(task_id)
            cur.execute(f"UPDATE tasks SET {', '.join(update_fields)}, updated_at = NOW() WHERE id = %s", params)
            conn.commit()
            return {'success': True}
        except Exception as e:
            logger.error(f"Update task DB error: {e}")
            return {'success': False, 'error': str(e)}

    @staticmethod
    def delete_task(task_id: str, user_id: str, role: str, tenant_id: str) -> Dict:
        try:
            conn = DB.get_conn()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute("""
                SELECT t.*, p.tenant_id, pm.project_role,
                       (t.created_by = %s) as is_creator
                FROM tasks t
                JOIN projects p ON t.project_id = p.id
                LEFT JOIN project_members pm ON p.id = pm.project_id AND pm.user_id = %s
                WHERE t.id = %s
            """, (user_id, user_id, task_id))
            task = cur.fetchone()
            if not task:
                return {'success': False, 'error': 'Task not found'}

            if role == 'user' and not task['is_creator']:
                return {'success': False, 'error': 'You can only delete tasks you created'}
            if role == 'team_lead' and task.get('project_role') not in ['team_lead', 'owner']:
                return {'success': False, 'error': 'You can only delete tasks in projects you lead'}

            cur.execute("DELETE FROM tasks WHERE id = %s", (task_id,))
            conn.commit()
            return {'success': True}
        except Exception as e:
            logger.error(f"Delete task DB error: {e}")
            return {'success': False, 'error': str(e)}

    @staticmethod
    def get_stats(user_id: str, role: str, tenant_id: str) -> Dict:
        conn = DB.get_conn()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        if role == 'super_admin':
            cur.execute("""
                SELECT 
                    (SELECT COUNT(*) FROM tenants WHERE is_active) as total_companies,
                    (SELECT COUNT(*) FROM users WHERE is_active) as total_users,
                    (SELECT COUNT(*) FROM projects WHERE is_active) as total_projects,
                    (SELECT COUNT(*) FROM tasks) as total_tasks
            """)
        elif role == 'tenant_admin':
            cur.execute("""
                SELECT 
                    (SELECT COUNT(*) FROM users WHERE tenant_id = %s AND is_active) as total_users,
                    (SELECT COUNT(*) FROM projects WHERE tenant_id = %s AND is_active) as total_projects,
                    COUNT(*) as total_tasks,
                    COUNT(CASE WHEN status = 'completed' THEN 1 END) as completed_tasks,
                    COUNT(CASE WHEN status != 'completed' THEN 1 END) as pending_tasks,
                    COUNT(CASE WHEN due_date < NOW() AND status != 'completed' THEN 1 END) as overdue_tasks
                FROM tasks t
                JOIN projects p ON t.project_id = p.id
                WHERE p.tenant_id = %s
            """, (tenant_id, tenant_id, tenant_id))
        elif role == 'team_lead':
            cur.execute("""
                SELECT 
                    COUNT(DISTINCT p.id) as total_projects,
                    COUNT(t.id) as total_tasks,
                    COUNT(CASE WHEN t.status = 'completed' THEN 1 END) as completed_tasks,
                    COUNT(CASE WHEN t.status != 'completed' THEN 1 END) as pending_tasks,
                    COUNT(CASE WHEN t.due_date < NOW() AND t.status != 'completed' THEN 1 END) as overdue_tasks
                FROM tasks t
                JOIN projects p ON t.project_id = p.id
                JOIN project_members pm ON p.id = pm.project_id
                WHERE pm.user_id = %s AND pm.project_role IN ('team_lead', 'owner')
            """, (user_id,))
        else:
            cur.execute("""
                SELECT 
                    COUNT(DISTINCT p.id) as total_projects,
                    COUNT(t.id) as total_tasks,
                    COUNT(CASE WHEN t.status = 'completed' THEN 1 END) as completed_tasks,
                    COUNT(CASE WHEN t.status != 'completed' THEN 1 END) as pending_tasks,
                    COUNT(CASE WHEN t.due_date < NOW() AND t.status != 'completed' THEN 1 END) as overdue_tasks
                FROM tasks t
                JOIN projects p ON t.project_id = p.id
                WHERE t.assignee_id = %s OR t.created_by = %s
            """, (user_id, user_id))
        return dict(cur.fetchone() or {})

# ============ DECORATORS ============
class User:
    def __init__(self, data):
        self.__dict__.update(data)

def require_auth(f):
    @wraps(f)
    def wrap(*args, **kwargs):
        token = session.get('session_token')
        if not token:
            return redirect('/login') if not request.path.startswith('/api/') else (jsonify({'success': False, 'error': 'Auth required'}), 401)
        user = DB.verify_session(token)
        if not user:
            session.clear()
            return redirect('/login')
        request.user = User(user)
        return f(*args, **kwargs)
    return wrap

def require_role(*roles):
    def deco(f):
        @wraps(f)
        @require_auth
        def wrap(*args, **kwargs):
            if request.user.role not in roles:
                return (jsonify({'success': False, 'error': 'Insufficient permissions'}), 403)
            return f(*args, **kwargs)
        return wrap
    return deco

# ============ HELPERS ============
def resolve_task_by_identifier(identifier: str, tasks: List[Dict]) -> Optional[str]:
    """Resolve 'task 3', '#abc', or title substring → task ID"""
    if not identifier or not tasks:
        return None

    # Try numeric index
    if identifier.isdigit():
        idx = int(identifier) - 1
        if 0 <= idx < len(tasks):
            return tasks[idx]['id']

    # Try prefix match (e.g., #abc123)
    if identifier.startswith('#'):
        prefix = identifier[1:].lower()
        for t in tasks:
            if t['id'].lower().startswith(prefix):
                return t['id']

    # Try title fuzzy match
    ident_lower = identifier.lower()
    for t in tasks:
        if ident_lower in t['title'].lower():
            return t['id']
    return None

# ============ ROUTES ============
@app.route('/')
def index():
    return redirect('/login')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'GET':
        return render_template('login.html')
    email = request.form.get('email', '').strip()
    password = request.form.get('password', '')
    user = DB.verify_user(email, password)
    if user:
        token = DB.create_session(user['id'])
        if token:
            session['session_token'] = token
            # Initialize AI chat history per session
            session['ai_chat_history'] = []
            session['ai_pending_action'] = None
            session.permanent = True
            return redirect('/dashboard')
    return render_template('login.html', error="Invalid credentials")

@app.route('/logout')
def logout():
    session.clear()
    return redirect('/login')

@app.route('/dashboard')
@require_auth
def dashboard():
    # Ensure session has chat state
    if 'ai_chat_history' not in session:
        session['ai_chat_history'] = []
    if 'ai_pending_action' not in session:
        session['ai_pending_action'] = None

    if request.user.role == 'super_admin':
        return render_template('super_admin_dashboard.html', user=request.user.__dict__)
    return render_template('dashboard.html', user=request.user.__dict__)

# ============ API ============
@app.route('/api/dashboard/stats')
@require_auth
def api_stats():
    stats = DB.get_stats(request.user.id, request.user.role, request.user.tenant_id)
    return jsonify({'success': True, 'stats': stats})

@app.route('/api/projects')
@require_auth
def api_projects():
    projects = DB.get_projects(request.user.id, request.user.role, request.user.tenant_id)
    return jsonify({'success': True, 'projects': projects})

@app.route('/api/tasks')
@require_auth
def api_tasks():
    project_id = request.args.get('project_id')
    tasks = DB.get_tasks(request.user.id, request.user.role, request.user.tenant_id, project_id)
    return jsonify({'success': True, 'tasks': tasks})

@app.route('/api/tasks', methods=['POST'])
@require_auth
def api_create_task():
    data = request.json
    if not data or not data.get('title') or not data.get('project_id'):
        return jsonify({'success': False, 'error': 'title and project_id required'}), 400
    result = DB.create_task(data, request.user.id, request.user.role, request.user.tenant_id)
    return jsonify(result)

@app.route('/api/tasks/<task_id>', methods=['PUT'])
@require_auth
def api_update_task(task_id):
    data = request.json
    if not data:
        return jsonify({'success': False, 'error': 'data required'}), 400
    result = DB.update_task(task_id, data, request.user.id, request.user.role, request.user.tenant_id)
    return jsonify(result)

@app.route('/api/tasks/<task_id>', methods=['DELETE'])
@require_auth
def api_delete_task(task_id):
    result = DB.delete_task(task_id, request.user.id, request.user.role, request.user.tenant_id)
    return jsonify(result)

@app.route('/api/ai/command', methods=['POST'])
@require_auth
def api_ai():
    global ai_manager
    if not ai_manager:
        return jsonify({
            'success': True,
            'ai_response': {
                'response': "⚠️ AI is disabled. Set `GROQ_API_KEY` in `.env` to enable smart assistance.",
                'type': 'info',
                'allowed': False
            }
        })

    data = request.json
    user_message = (data.get('command') or '').strip()
    if not user_message:
        return jsonify({'success': False, 'error': 'command required'}), 400

    # Initialize/fetch session state
    chat_history = session.get('ai_chat_history', [])
    pending_action = session.get('ai_pending_action', None)

    # Fetch live context
    projects = DB.get_projects(request.user.id, request.user.role, request.user.tenant_id)
    tasks = DB.get_tasks(request.user.id, request.user.role, request.user.tenant_id)

    # Add user message to history
    chat_history.append({"role": "user", "content": user_message})

    # Let AI process with history & pending state
    ai_resp = ai_manager.generate_response(
        user_message=user_message,
        user_data={
            'full_name': request.user.full_name,
            'role': request.user.role,
            'tenant_name': request.user.tenant_name
        },
        chat_history=chat_history,
        projects=projects,
        tasks=tasks,
        pending_action=pending_action
    )

    # Handle follow-up questions — store partial data
    if ai_resp.get('type') == 'question' and ai_resp.get('data_needed'):
        # Merge new data into pending action
        new_data = ai_resp.get('parameters', {})
        if pending_action and pending_action.get('parameters'):
            new_data = {**pending_action.get('parameters', {}), **new_data}
        session['ai_pending_action'] = {
            'action': pending_action.get('action') if pending_action else ai_resp.get('action', 'none'),
            'parameters': new_data
        }

    # Handle executable actions
    elif ai_resp.get('type') == 'action' and ai_resp.get('allowed') and ai_resp.get('action') != 'none':
        action = ai_resp['action']
        params = ai_resp.get('parameters', {})
        executed = False
        error = None

        try:
            if action == 'create_task':
                if not params.get('title'):
                    ai_resp.update({
                        'response': "❌ Missing task title. Let’s start over — what’s the task?",
                        'type': 'question',
                        'data_needed': ['title'],
                        'parameters': {}
                    })
                elif not params.get('project_id'):
                    # Ask for project
                    ai_resp.update({
                        'response': f"Got the title: *{params['title']}*. Which project should it belong to?",
                        'type': 'question',
                        'data_needed': ['project_id'],
                        'parameters': params
                    })
                    session['ai_pending_action'] = {'action': 'create_task', 'parameters': params}
                else:
                    # Execute
                    res = DB.create_task(params, request.user.id, request.user.role, request.user.tenant_id)
                    if res['success']:
                        ai_resp['response'] += f" ✅ Created task **{res['task']['title']}** (#{res['task']['id'][:6]})."
                        executed = True
                    else:
                        error = res['error']

            elif action == 'complete_task':
                tid = resolve_task_by_identifier(params.get('task_identifier') or params.get('task_id'), tasks)
                if not tid:
                    ai_resp.update({
                        'response': "I couldn’t find that task. Can you say the number, ID (e.g., #abc), or part of the title?",
                        'type': 'question',
                        'data_needed': ['task_identifier'],
                        'parameters': {}
                    })
                else:
                    res = DB.update_task(tid, {'status': 'completed'}, request.user.id, request.user.role, request.user.tenant_id)
                    if res['success']:
                        ai_resp['response'] += " ✅ Marked as completed."
                        executed = True
                    else:
                        error = res['error']

            elif action == 'delete_task':
                tid = resolve_task_by_identifier(params.get('task_identifier') or params.get('task_id'), tasks)
                if not tid:
                    ai_resp.update({
                        'response': "Which task should I delete? Try: ‘task 2’, ‘#xyz’, or part of the title.",
                        'type': 'question',
                        'data_needed': ['task_identifier'],
                        'parameters': {}
                    })
                else:
                    res = DB.delete_task(tid, request.user.id, request.user.role, request.user.tenant_id)
                    if res['success']:
                        ai_resp['response'] += " 🗑️ Task deleted."
                        executed = True
                    else:
                        error = res['error']

            elif action == 'list_tasks':
                filter_type = params.get('filter')
                if filter_type == 'overdue':
                    filtered = [t for t in tasks if not t['status'] == 'completed' and t.get('due_date') and datetime.fromisoformat(t['due_date'].replace('Z', '+00:00')) < datetime.utcnow()]
                    count = len(filtered)
                    ai_resp['response'] = f"You have **{count} overdue task{'s' if count != 1 else ''}**." + (f" Use the Tasks tab to view them." if count > 0 else "")
                else:
                    ai_resp['response'] = f"You have **{len(tasks)} tasks**. Use the Tasks list or Kanban view to manage them."

            if error:
                ai_resp.update({
                    'response': f"❌ Failed: {error}",
                    'type': 'error',
                    'allowed': False
                })

            if executed:
                # Reset pending state
                session['ai_pending_action'] = None

        except Exception as e:
            logger.error(f"AI action execution error: {e}")
            ai_resp.update({
                'response': "⚠️ Something went wrong. Try that action manually.",
                'type': 'error',
                'allowed': False
            })

    # Add AI response to history
    chat_history.append({"role": "assistant", "content": ai_resp['response']})
    # Trim to last 10 messages to avoid context explosion
    if len(chat_history) > 10:
        chat_history = chat_history[-10:]
    session['ai_chat_history'] = chat_history

    return jsonify({
        'success': True,
        'ai_response': ai_resp
    })

# ============ TEMPLATES ============
@app.route('/templates/<name>')
def template(name):
    return render_template(name)

if __name__ == '__main__':
    port = int(os.getenv('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=True)