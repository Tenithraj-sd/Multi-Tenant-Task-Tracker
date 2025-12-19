#!/usr/bin/env python3
"""
Smart AI Task Manager - Simplified Version
Direct action execution without unnecessary questions
"""

from flask import Flask, render_template, request, jsonify, session
from flask_cors import CORS
import psycopg2
from psycopg2.extras import RealDictCursor
import os
from datetime import datetime, timedelta
from groq import Groq
import json
import uuid
import re
import traceback
from typing import Dict, List, Optional, Any

# ============ CONFIGURATION ============
app = Flask(__name__)
CORS(app)
app.secret_key = 'smart-ai-task-manager-simple-v1'
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=7)

DATABASE_URL = 'postgresql://a:Uqmab6Fqu9InutlVji2XFq9ljN6f2sRN@dpg-d522psbuibrs739lg690-a.oregon-postgres.render.com/a_8jyh'
GROQ_API_KEY = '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'

# ============ DATABASE MANAGER ============
class DatabaseManager:
    """Manages database connections and operations"""
    
    @staticmethod
    def get_connection():
        """Get database connection"""
        return psycopg2.connect(DATABASE_URL, sslmode='require')
    
    @staticmethod
    def init_database():
        """Initialize database tables"""
        try:
            conn = DatabaseManager.get_connection()
            cur = conn.cursor()
            
            # Create tables if they don't exist
            cur.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    user_id VARCHAR(50) PRIMARY KEY,
                    created_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_active TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)
            
            cur.execute("""
                CREATE TABLE IF NOT EXISTS tasks (
                    id SERIAL PRIMARY KEY,
                    user_id VARCHAR(50) NOT NULL,
                    task_str TEXT NOT NULL,
                    description TEXT,
                    created_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    deadline DATE,
                    status VARCHAR(20) DEFAULT 'pending',
                    priority VARCHAR(10) DEFAULT 'medium',
                    category VARCHAR(50),
                    tags TEXT[],
                    completed_at TIMESTAMP,
                    last_modified TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)
            
            # Create indexes
            cur.execute("CREATE INDEX IF NOT EXISTS idx_tasks_user ON tasks(user_id);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_tasks_deadline ON tasks(deadline);")
            
            conn.commit()
            cur.close()
            conn.close()
            
            print("✅ Database initialized successfully!")
            return True
            
        except Exception as e:
            print(f"Database initialization error: {e}")
            return False
    
    @staticmethod
    def ensure_user_exists(user_id: str) -> bool:
        """Ensure user exists in database"""
        try:
            conn = DatabaseManager.get_connection()
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO users (user_id) 
                VALUES (%s) 
                ON CONFLICT (user_id) DO UPDATE 
                SET last_active = CURRENT_TIMESTAMP
                RETURNING user_id;
            """, (user_id,))
            conn.commit()
            cur.close()
            conn.close()
            return True
        except Exception as e:
            print(f"Error ensuring user exists: {e}")
            return False
    
    @staticmethod
    def get_user_tasks(user_id: str, filters: Dict = None) -> List[Dict]:
        """Get tasks for user"""
        try:
            conn = DatabaseManager.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            
            query = """
                SELECT id, task_str, description, 
                       TO_CHAR(created_date, 'YYYY-MM-DD') as created_date,
                       TO_CHAR(deadline, 'YYYY-MM-DD') as deadline,
                       status, priority, category, tags,
                       TO_CHAR(completed_at, 'YYYY-MM-DD') as completed_at
                FROM tasks 
                WHERE user_id = %s
            """
            params = [user_id]
            
            if filters and filters.get('status'):
                if filters['status'] == 'pending':
                    query += " AND status = 'pending'"
                elif filters['status'] == 'completed':
                    query += " AND status = 'completed'"
                elif filters['status'] == 'overdue':
                    query += " AND deadline < CURRENT_DATE AND status != 'completed'"
                elif filters['status'] == 'today':
                    query += " AND deadline = CURRENT_DATE"
            
            if filters and filters.get('search'):
                query += " AND (task_str ILIKE %s OR description ILIKE %s)"
                params.extend([f"%{filters['search']}%", f"%{filters['search']}%"])
            
            query += " ORDER BY deadline NULLS LAST, created_date DESC"
            
            cur.execute(query, params)
            rows = cur.fetchall()
            
            tasks = []
            for row in rows:
                task = dict(row)
                
                # Calculate display status
                if task['status'] == 'completed':
                    task['display_status'] = 'completed'
                elif task['deadline']:
                    try:
                        deadline_date = datetime.strptime(task['deadline'], '%Y-%m-%d').date()
                        today = datetime.now().date()
                        if deadline_date < today:
                            task['display_status'] = 'overdue'
                        elif deadline_date == today:
                            task['display_status'] = 'today'
                        else:
                            task['display_status'] = 'pending'
                    except:
                        task['display_status'] = 'pending'
                else:
                    task['display_status'] = 'pending'
                
                tasks.append(task)
            
            cur.close()
            conn.close()
            return tasks
            
        except Exception as e:
            print(f"Error getting tasks: {e}")
            return []
    
    @staticmethod
    def create_task(task_data: Dict) -> bool:
        """Create a new task"""
        try:
            conn = DatabaseManager.get_connection()
            cur = conn.cursor()
            
            cur.execute("""
                INSERT INTO tasks 
                (user_id, task_str, description, deadline, priority, category, tags, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id;
            """, (
                task_data['user_id'], 
                task_data['task_str'], 
                task_data.get('description', ''),
                task_data.get('deadline'),
                task_data.get('priority', 'medium'),
                task_data.get('category', ''),
                task_data.get('tags', []),
                task_data.get('status', 'pending')
            ))
            
            conn.commit()
            cur.close()
            conn.close()
            return True
            
        except Exception as e:
            print(f"Error creating task: {e}")
            return False
    
    @staticmethod
    def update_task(task_id: int, user_id: str, updates: Dict) -> bool:
        """Update task"""
        try:
            conn = DatabaseManager.get_connection()
            cur = conn.cursor()
            
            set_clauses = []
            params = []
            
            for field, value in updates.items():
                if value is not None:
                    set_clauses.append(f"{field} = %s")
                    params.append(value)
            
            if not set_clauses:
                return False
            
            set_clauses.append("last_modified = CURRENT_TIMESTAMP")
            query = f"""
                UPDATE tasks 
                SET {', '.join(set_clauses)}
                WHERE id = %s AND user_id = %s
            """
            params.extend([task_id, user_id])
            
            cur.execute(query, params)
            conn.commit()
            
            success = cur.rowcount > 0
            cur.close()
            conn.close()
            return success
            
        except Exception as e:
            print(f"Error updating task: {e}")
            return False
    
    @staticmethod
    def delete_task(task_id: int, user_id: str) -> bool:
        """Delete task"""
        try:
            conn = DatabaseManager.get_connection()
            cur = conn.cursor()
            
            cur.execute("DELETE FROM tasks WHERE id = %s AND user_id = %s", (task_id, user_id))
            conn.commit()
            
            success = cur.rowcount > 0
            cur.close()
            conn.close()
            return success
            
        except Exception as e:
            print(f"Error deleting task: {e}")
            return False
    
    @staticmethod
    def get_user_stats(user_id: str) -> Dict:
        """Get user statistics"""
        try:
            conn = DatabaseManager.get_connection()
            cur = conn.cursor()
            
            cur.execute("""
                SELECT 
                    COUNT(*) as total,
                    COUNT(CASE WHEN status = 'completed' THEN 1 END) as completed,
                    COUNT(CASE WHEN status = 'pending' THEN 1 END) as pending,
                    COUNT(CASE WHEN deadline < CURRENT_DATE AND status != 'completed' THEN 1 END) as overdue,
                    COUNT(CASE WHEN deadline = CURRENT_DATE AND status != 'completed' THEN 1 END) as today
                FROM tasks 
                WHERE user_id = %s;
            """, (user_id,))
            
            row = cur.fetchone()
            cur.close()
            conn.close()
            
            if row:
                return {
                    'total': row[0] or 0,
                    'completed': row[1] or 0,
                    'pending': row[2] or 0,
                    'overdue': row[3] or 0,
                    'today': row[4] or 0
                }
            return {}
            
        except Exception as e:
            print(f"Error getting stats: {e}")
            return {}

# ============ SIMPLE AI MANAGER ============
class SimpleAIManager:
    """Simple AI manager that executes actions directly"""
    
    def __init__(self, api_key: str):
        self.client = Groq(api_key=api_key)
        self.model = "llama-3.1-8b-instant"
    
    def process_command(self, user_input: str, user_id: str, current_tasks: List[Dict]) -> Dict:
        """Process user command with direct action execution"""
        try:
            # Format current tasks for context
            tasks_context = ""
            for task in current_tasks[:5]:
                tasks_context += f"- #{task['id']}: {task['task_str']}"
                if task['status'] == 'completed':
                    tasks_context += " (✅ Completed)"
                elif task.get('display_status') == 'overdue':
                    tasks_context += " (⚠️ Overdue)"
                elif task.get('display_status') == 'today':
                    tasks_context += " (📅 Today)"
                tasks_context += f" | Priority: {task.get('priority', 'medium')}"
                if task['deadline']:
                    tasks_context += f" | Due: {task['deadline']}"
                tasks_context += "\n"
            
            system_prompt = f"""You are an AI Task Manager. Process user commands IMMEDIATELY without unnecessary questions.

CURRENT DATE: {datetime.now().strftime('%A, %B %d, %Y')}

USER'S CURRENT TASKS (first 5):
{tasks_context if current_tasks else "No tasks yet."}

USER COMMAND: "{user_input}"

COMMAND PATTERNS TO RECOGNIZE:

1. CREATE TASK:
   - "Add [task] by/for [date]" → Create task immediately
   - "Create task [description]" → Create task immediately
   - "Add [task] with [priority] priority" → Create task immediately
   Example: "Add meeting prep for Monday" → Create task "meeting prep" with deadline next Monday

2. COMPLETE TASK:
   - "Mark task [number] as done/completed" → Mark task as completed immediately
   - "Complete task [number]" → Mark task as completed immediately

3. DELETE TASK:
   - "Delete task [number]" → Delete task immediately
   - "Remove task [number]" → Delete task immediately

4. LIST TASKS:
   - "Show [pending/completed/overdue] tasks" → List tasks immediately
   - "What's due [today/this week]?" → List tasks immediately

5. UPDATE TASK:
   - "Update task [number] [field] to [value]" → Update task immediately
   - "Change task [number] deadline to [date]" → Update task immediately

DATE PARSING:
- "today" → {datetime.now().strftime('%Y-%m-%d')}
- "tomorrow" → {(datetime.now() + timedelta(days=1)).strftime('%Y-%m-%d')}
- "Monday" → Next Monday's date
- "22/12" → 2024-12-22 (assume current year if not specified)
- "22/12/2024" → 2024-12-22

RESPONSE FORMAT (JSON):
{{
    "response": "Your confirmation message",
    "action": "create|complete|delete|list|update|none",
    "task_data": {{
        "task_id": null,
        "task_str": null,
        "deadline": null,
        "priority": "medium",
        "status": "pending"
    }}
}}

RULES:
1. EXTRACT information directly from user's command
2. EXECUTE action immediately if you have enough information
3. Only ask for clarification if CRITICAL information is missing
4. NEVER ask for information that can be reasonably inferred
5. Be CONFIDENT in your extraction

EXAMPLES:
1. User: "Add meeting prep for Monday"
   → {{
        "response": "✅ Added task: meeting prep (due next Monday)",
        "action": "create",
        "task_data": {{"task_str": "meeting prep", "deadline": "{self._get_next_monday()}"}}
   }}

2. User: "Add urgent bug fix for today"
   → {{
        "response": "✅ Added task: urgent bug fix (due today, priority: urgent)",
        "action": "create",
        "task_data": {{"task_str": "urgent bug fix", "deadline": "{datetime.now().strftime('%Y-%m-%d')}", "priority": "urgent"}}
   }}

3. User: "Mark task 3 as completed"
   → {{
        "response": "✅ Task #3 marked as completed!",
        "action": "complete",
        "task_data": {{"task_id": 3, "status": "completed"}}
   }}

4. User: "Delete task 5"
   → {{
        "response": "🗑️ Task #5 deleted.",
        "action": "delete",
        "task_data": {{"task_id": 5}}
   }}

5. User: "Show pending tasks"
   → {{
        "response": "Here are your pending tasks...",
        "action": "list",
        "task_data": {{}}
   }}

6. User: "add meeting prep task with due 22/12/2025 and with high priority"
   → {{
        "response": "✅ Added task: meeting prep (due 2025-12-22, priority: high)",
        "action": "create",
        "task_data": {{"task_str": "meeting prep", "deadline": "2025-12-22", "priority": "high"}}
   }}

IMPORTANT: When user provides complete information (like example 6), execute IMMEDIATELY without asking questions.
"""
            
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_input}
                ],
                temperature=0.2,
                max_tokens=500,
                response_format={"type": "json_object"}
            )
            
            result = json.loads(response.choices[0].message.content)
            
            # Parse dates in task_data
            if result.get('task_data') and result['task_data'].get('deadline'):
                parsed_date = self._parse_date(result['task_data']['deadline'])
                if parsed_date:
                    result['task_data']['deadline'] = parsed_date
            
            return result
            
        except Exception as e:
            print(f"AI processing error: {e}")
            return {
                "response": "Let me process that for you...",
                "action": "none",
                "task_data": {}
            }
    
    def _parse_date(self, date_str: str) -> Optional[str]:
        """Parse natural language date to YYYY-MM-DD"""
        if not date_str or not isinstance(date_str, str):
            return None
        
        date_str = date_str.lower().strip()
        today = datetime.now()
        
        # Quick mappings
        mappings = {
            'today': today,
            'tomorrow': today + timedelta(days=1),
            'yesterday': today - timedelta(days=1),
            'day after tomorrow': today + timedelta(days=2),
            'next week': today + timedelta(days=7),
        }
        
        if date_str in mappings:
            return mappings[date_str].strftime('%Y-%m-%d')
        
        # Days of week
        days = {
            'sunday': 0, 'monday': 1, 'tuesday': 2, 'wednesday': 3,
            'thursday': 4, 'friday': 5, 'saturday': 6,
            'sun': 0, 'mon': 1, 'tue': 2, 'wed': 3, 'thu': 4, 'fri': 5, 'sat': 6
        }
        
        for day_name, day_num in days.items():
            if day_name in date_str:
                target_day = day_num
                current_day = today.weekday()
                days_ahead = target_day - current_day
                if days_ahead <= 0:
                    days_ahead += 7
                return (today + timedelta(days=days_ahead)).strftime('%Y-%m-%d')
        
        # Date formats to try
        date_formats = [
            ('%Y-%m-%d', None),
            ('%d/%m/%Y', None),
            ('%d-%m-%Y', None),
            ('%d/%m/%y', None),
            ('%d-%m-%y', None),
            ('%d %B %Y', None),
            ('%d %b %Y', None),
            ('%B %d %Y', None),
            ('%b %d %Y', None),
            ('%d/%m', lambda d: d.replace(year=today.year)),
            ('%d-%m', lambda d: d.replace(year=today.year)),
        ]
        
        for fmt, adjust_func in date_formats:
            try:
                parsed = datetime.strptime(date_str, fmt)
                if adjust_func:
                    parsed = adjust_func(parsed)
                return parsed.strftime('%Y-%m-%d')
            except ValueError:
                continue
        
        return None
    
    def _get_next_monday(self) -> str:
        """Get next Monday's date"""
        today = datetime.now()
        days_ahead = 0 - today.weekday()
        if days_ahead <= 0:
            days_ahead += 7
        return (today + timedelta(days=days_ahead)).strftime('%Y-%m-%d')

# Initialize AI Manager
ai_manager = SimpleAIManager(GROQ_API_KEY)

# ============ FLASK ROUTES ============
@app.route('/')
def index():
    """Main page"""
    # Initialize database
    DatabaseManager.init_database()
    
    if 'user_id' not in session:
        session['user_id'] = f"user_{uuid.uuid4().hex[:8]}"
        session.permanent = True
    
    # Ensure user exists
    DatabaseManager.ensure_user_exists(session['user_id'])
    
    return render_template('index_simple.html', user_id=session['user_id'])

@app.route('/api/tasks', methods=['GET'])
def get_tasks():
    """Get tasks with filters"""
    try:
        user_id = session.get('user_id')
        if not user_id:
            return jsonify({'success': False, 'error': 'User not found'}), 401
        
        filters = {}
        filters['status'] = request.args.get('status', 'all')
        filters['search'] = request.args.get('search', '')
        
        tasks = DatabaseManager.get_user_tasks(user_id, filters)
        
        return jsonify({
            'success': True,
            'tasks': tasks,
            'count': len(tasks)
        })
        
    except Exception as e:
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/tasks', methods=['POST'])
def create_task():
    """Create new task"""
    try:
        user_id = session.get('user_id')
        if not user_id:
            return jsonify({'success': False, 'error': 'User not found'}), 401
        
        data = request.json
        
        task_data = {
            'user_id': user_id,
            'task_str': data.get('task_str', '').strip(),
            'description': data.get('description', ''),
            'deadline': data.get('deadline'),
            'priority': data.get('priority', 'medium'),
            'category': data.get('category', ''),
            'tags': data.get('tags', []),
            'status': data.get('status', 'pending')
        }
        
        if not task_data['task_str']:
            return jsonify({'success': False, 'error': 'Task description required'}), 400
        
        success = DatabaseManager.create_task(task_data)
        
        if success:
            return jsonify({
                'success': True,
                'message': 'Task created successfully'
            })
        else:
            return jsonify({'success': False, 'error': 'Failed to create task'}), 500
        
    except Exception as e:
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/tasks/<int:task_id>', methods=['PUT'])
def update_task(task_id):
    """Update task"""
    try:
        user_id = session.get('user_id')
        if not user_id:
            return jsonify({'success': False, 'error': 'User not found'}), 401
        
        data = request.json
        updates = {}
        
        for field in ['task_str', 'description', 'deadline', 'priority', 'status', 'category', 'tags']:
            if field in data:
                updates[field] = data[field]
        
        if not updates:
            return jsonify({'success': False, 'error': 'No fields to update'}), 400
        
        success = DatabaseManager.update_task(task_id, user_id, updates)
        
        if success:
            return jsonify({
                'success': True,
                'message': f'Task #{task_id} updated successfully'
            })
        else:
            return jsonify({'success': False, 'error': 'Task not found'}), 404
        
    except Exception as e:
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/tasks/<int:task_id>/complete', methods=['PUT'])
def complete_task(task_id):
    """Mark task as completed"""
    try:
        user_id = session.get('user_id')
        if not user_id:
            return jsonify({'success': False, 'error': 'User not found'}), 401
        
        success = DatabaseManager.update_task(task_id, user_id, {'status': 'completed'})
        
        if success:
            return jsonify({
                'success': True,
                'message': f'Task #{task_id} marked as completed'
            })
        else:
            return jsonify({'success': False, 'error': 'Task not found'}), 404
        
    except Exception as e:
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/tasks/<int:task_id>', methods=['DELETE'])
def delete_task(task_id):
    """Delete task"""
    try:
        user_id = session.get('user_id')
        if not user_id:
            return jsonify({'success': False, 'error': 'User not found'}), 401
        
        success = DatabaseManager.delete_task(task_id, user_id)
        
        if success:
            return jsonify({
                'success': True,
                'message': f'Task #{task_id} deleted successfully'
            })
        else:
            return jsonify({'success': False, 'error': 'Task not found'}), 404
        
    except Exception as e:
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/ai/command', methods=['POST'])
def ai_command():
    """Process AI command - SIMPLIFIED VERSION"""
    try:
        user_id = session.get('user_id')
        if not user_id:
            return jsonify({'success': False, 'error': 'User not found'}), 401
        
        data = request.json
        user_message = data.get('message', '').strip()
        
        if not user_message:
            return jsonify({'success': False, 'error': 'Message required'}), 400
        
        # Get current tasks for context
        current_tasks = DatabaseManager.get_user_tasks(user_id)
        
        # Process with AI manager
        ai_response = ai_manager.process_command(user_message, user_id, current_tasks)
        
        # Execute the action immediately based on AI response
        task_data = ai_response.get('task_data', {})
        action = ai_response.get('action', 'none')
        
        success = False
        action_message = ""
        
        if action == 'create' and task_data.get('task_str'):
            # Create task
            task_info = {
                'user_id': user_id,
                'task_str': task_data['task_str'],
                'deadline': task_data.get('deadline'),
                'priority': task_data.get('priority', 'medium'),
                'status': task_data.get('status', 'pending')
            }
            success = DatabaseManager.create_task(task_info)
            action_message = "Task created successfully!"
            
        elif action == 'complete' and task_data.get('task_id'):
            # Complete task
            success = DatabaseManager.update_task(
                task_data['task_id'], 
                user_id, 
                {'status': 'completed'}
            )
            action_message = f"Task #{task_data['task_id']} marked as completed!"
            
        elif action == 'delete' and task_data.get('task_id'):
            # Delete task
            success = DatabaseManager.delete_task(task_data['task_id'], user_id)
            action_message = f"Task #{task_data['task_id']} deleted!"
            
        elif action == 'update' and task_data.get('task_id'):
            # Update task
            updates = {}
            for field in ['task_str', 'deadline', 'priority', 'status']:
                if field in task_data and task_data[field] is not None:
                    updates[field] = task_data[field]
            
            if updates:
                success = DatabaseManager.update_task(task_data['task_id'], user_id, updates)
                action_message = f"Task #{task_data['task_id']} updated!"
        
        # Get updated tasks
        updated_tasks = []
        if action != 'none':
            updated_tasks = DatabaseManager.get_user_tasks(user_id)
        
        return jsonify({
            'success': True,
            'ai_response': ai_response,
            'action_performed': action != 'none',
            'action_success': success,
            'action_message': action_message,
            'updated_tasks': updated_tasks if updated_tasks else None
        })
        
    except Exception as e:
        traceback.print_exc()
        return jsonify({
            'success': False,
            'error': str(e),
            'ai_response': {
                'response': "Sorry, I encountered an error. Please try again.",
                'action': 'none',
                'task_data': {}
            }
        }), 500

@app.route('/api/stats', methods=['GET'])
def get_stats():
    """Get statistics"""
    try:
        user_id = session.get('user_id')
        if not user_id:
            return jsonify({'success': False, 'error': 'User not found'}), 401
        
        stats = DatabaseManager.get_user_stats(user_id)
        
        return jsonify({
            'success': True,
            'stats': stats
        })
        
    except Exception as e:
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/quick-commands', methods=['GET'])
def get_quick_commands():
    """Get quick command examples"""
    commands = [
        "Add meeting prep for Monday",
        "Show pending tasks",
        "Mark task 3 as completed",
        "Delete task 5"
    ]
    
    return jsonify({
        'success': True,
        'commands': commands
    })

@app.route('/api/health', methods=['GET'])
def health_check():
    """Health check endpoint"""
    try:
        conn = DatabaseManager.get_connection()
        cur = conn.cursor()
        cur.execute("SELECT 1;")
        cur.close()
        conn.close()
        
        return jsonify({
            'status': 'healthy',
            'database': 'connected',
            'timestamp': datetime.now().isoformat()
        })
    except Exception as e:
        return jsonify({'status': 'unhealthy', 'error': str(e)}), 500

# ============ MAIN ============
if __name__ == '__main__':
    print("\n" + "="*60)
    print("🚀 SMART AI TASK MANAGER - SIMPLIFIED VERSION")
    print("="*60)
    print(f"🌐 Server: http://localhost:5000")
    print(f"🤖 AI Model: llama-3.1-8b-instant")
    print("💬 Features: Direct action execution, No unnecessary questions")
    print("="*60)
    
    # Initialize database
    DatabaseManager.init_database()
    
    app.run(debug=True, host='0.0.0.0', port=5000)