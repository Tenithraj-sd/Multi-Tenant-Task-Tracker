#!/usr/bin/env python3
"""
Enhanced Database Setup for Strict Role-Based AI Task Manager
Creates all tables with strict role-based access control
"""

import os
import psycopg2
import bcrypt
import json
import uuid
from datetime import datetime, timedelta
from dotenv import load_dotenv

load_dotenv()

def setup_database():
    DATABASE_URL = os.getenv("DATABASE_URL")
    if not DATABASE_URL:
        print("❌ DATABASE_URL missing in .env")
        return False
    
    try:
        conn = psycopg2.connect(DATABASE_URL, sslmode='require')
        cur = conn.cursor()
        print("🔧 Setting up strict role-based database...")
        
        # Create extensions
        cur.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto;")
        cur.execute("CREATE EXTENSION IF NOT EXISTS \"uuid-ossp\";")
        
        # Drop existing tables in correct order
        tables = [
            'audit_logs', 'ai_chat_history', 'user_sessions', 'task_comments',
            'tasks', 'project_members', 'projects', 'users', 'tenants'
        ]
        
        for table in tables:
            try:
                cur.execute(f"DROP TABLE IF EXISTS {table} CASCADE;")
            except Exception as e:
                print(f"⚠️  Warning dropping {table}: {e}")
        
        # Drop types
        try:
            cur.execute("DROP TYPE IF EXISTS user_role CASCADE;")
            cur.execute("DROP TYPE IF EXISTS project_member_role CASCADE;")
            cur.execute("DROP TYPE IF EXISTS task_status CASCADE;")
            cur.execute("DROP TYPE IF EXISTS task_priority CASCADE;")
            cur.execute("DROP TYPE IF EXISTS audit_action CASCADE;")
        except:
            pass
        
        conn.commit()
        
        # Create enum types
        print("📝 Creating enum types...")
        cur.execute("""
            CREATE TYPE user_role AS ENUM ('super_admin', 'tenant_admin', 'team_lead', 'user');
            CREATE TYPE project_member_role AS ENUM ('owner', 'team_lead', 'member');
            CREATE TYPE task_status AS ENUM ('pending', 'in_progress', 'completed');
            CREATE TYPE task_priority AS ENUM ('urgent', 'high', 'medium', 'low');
            CREATE TYPE audit_action AS ENUM ('create', 'update', 'delete', 'login', 'logout', 'ai_command');
        """)
        
        # Create tables
        print("📊 Creating tables...")
        
        # Tenants (companies) - only super_admin can access
        cur.execute("""
            CREATE TABLE tenants (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                name VARCHAR(255) NOT NULL,
                domain VARCHAR(255) UNIQUE,
                settings JSONB DEFAULT '{"theme": "light", "timezone": "UTC", "date_format": "YYYY-MM-DD"}',
                created_at TIMESTAMP DEFAULT NOW(),
                updated_at TIMESTAMP DEFAULT NOW(),
                is_active BOOLEAN DEFAULT TRUE
            );
        """)
        
        # Users - tenant_admin manages within their tenant
        cur.execute("""
            CREATE TABLE users (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
                email VARCHAR(255) NOT NULL,
                password_hash TEXT NOT NULL,
                full_name VARCHAR(255) NOT NULL,
                role user_role DEFAULT 'user',
                department VARCHAR(100),
                settings JSONB DEFAULT '{"notifications": true, "theme": "auto", "language": "en"}',
                is_active BOOLEAN DEFAULT TRUE,
                is_email_verified BOOLEAN DEFAULT FALSE,
                last_login TIMESTAMP,
                login_count INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT NOW(),
                updated_at TIMESTAMP DEFAULT NOW(),
                CONSTRAINT unique_email_tenant UNIQUE(email, tenant_id)
            );
        """)
        
        # Projects - tenant_admin creates, team_lead manages assigned ones
        cur.execute("""
            CREATE TABLE projects (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
                name VARCHAR(255) NOT NULL,
                description TEXT,
                status VARCHAR(50) DEFAULT 'active',
                color VARCHAR(7) DEFAULT '#4361ee',
                created_by UUID NOT NULL REFERENCES users(id),
                created_at TIMESTAMP DEFAULT NOW(),
                updated_at TIMESTAMP DEFAULT NOW(),
                start_date DATE,
                end_date DATE,
                is_active BOOLEAN DEFAULT TRUE,
                tags TEXT[] DEFAULT '{}'
            );
        """)
        
        # Project Members - tenant_admin assigns, team_lead can view their team
        cur.execute("""
            CREATE TABLE project_members (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                project_role project_member_role DEFAULT 'member',
                joined_at TIMESTAMP DEFAULT NOW(),
                UNIQUE(project_id, user_id)
            );
        """)
        
        # Tasks - strict role-based permissions
        cur.execute("""
            CREATE TABLE tasks (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                title VARCHAR(255) NOT NULL,
                description TEXT,
                assignee_id UUID REFERENCES users(id) ON DELETE SET NULL,
                created_by UUID NOT NULL REFERENCES users(id),
                status task_status DEFAULT 'pending',
                priority task_priority DEFAULT 'medium',
                due_date DATE,
                estimated_hours DECIMAL(5,2),
                actual_hours DECIMAL(5,2) DEFAULT 0,
                tags TEXT[] DEFAULT '{}',
                ai_generated BOOLEAN DEFAULT FALSE,
                ai_confidence DECIMAL(3,2) DEFAULT 0.0,
                created_at TIMESTAMP DEFAULT NOW(),
                updated_at TIMESTAMP DEFAULT NOW(),
                completed_at TIMESTAMP
            );
        """)
        
        # User Sessions
        cur.execute("""
            CREATE TABLE user_sessions (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                session_token TEXT UNIQUE NOT NULL,
                ip_address INET,
                user_agent TEXT,
                device_info JSONB,
                created_at TIMESTAMP DEFAULT NOW(),
                expires_at TIMESTAMP NOT NULL,
                last_activity TIMESTAMP DEFAULT NOW(),
                is_active BOOLEAN DEFAULT TRUE
            );
        """)
        
        # AI Chat History
        cur.execute("""
            CREATE TABLE ai_chat_history (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
                message TEXT NOT NULL,
                response TEXT,
                command_type VARCHAR(50),
                action_performed BOOLEAN DEFAULT FALSE,
                success BOOLEAN DEFAULT TRUE,
                error_message TEXT,
                context_snapshot JSONB,
                metadata JSONB DEFAULT '{}',
                created_at TIMESTAMP DEFAULT NOW()
            );
        """)
        
        # Audit Logs
        cur.execute("""
            CREATE TABLE audit_logs (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
                user_id UUID REFERENCES users(id) ON DELETE SET NULL,
                action audit_action NOT NULL,
                resource_type VARCHAR(50) NOT NULL,
                resource_id UUID,
                old_values JSONB,
                new_values JSONB,
                ip_address INET,
                user_agent TEXT,
                metadata JSONB DEFAULT '{}',
                created_at TIMESTAMP DEFAULT NOW()
            );
        """)
        
        # Task Comments
        cur.execute("""
            CREATE TABLE task_comments (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                task_id UUID NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
                user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                content TEXT NOT NULL,
                is_edited BOOLEAN DEFAULT FALSE,
                created_at TIMESTAMP DEFAULT NOW(),
                updated_at TIMESTAMP DEFAULT NOW()
            );
        """)
        
        conn.commit()
        
        # Create indexes
        print("🔍 Creating indexes...")
        indexes = [
            # Users indexes
            "CREATE INDEX idx_users_tenant_role ON users(tenant_id, role, is_active);",
            "CREATE INDEX idx_users_email_tenant ON users(email, tenant_id);",
            
            # Projects indexes
            "CREATE INDEX idx_projects_tenant_status ON projects(tenant_id, status, is_active);",
            
            # Project Members indexes
            "CREATE INDEX idx_project_members_user ON project_members(user_id, project_role);",
            "CREATE INDEX idx_project_members_project ON project_members(project_id, project_role);",
            
            # Tasks indexes
            "CREATE INDEX idx_tasks_project_status ON tasks(project_id, status, due_date);",
            "CREATE INDEX idx_tasks_assignee_status ON tasks(assignee_id, status);",
            "CREATE INDEX idx_tasks_created_by ON tasks(created_by, created_at);",
            
            # User Sessions indexes
            "CREATE INDEX idx_user_sessions_token ON user_sessions(session_token) WHERE is_active = TRUE;",
            
            # AI Chat History indexes
            "CREATE INDEX idx_ai_chat_user_tenant ON ai_chat_history(user_id, tenant_id);",
            
            # Audit Logs indexes
            "CREATE INDEX idx_audit_tenant ON audit_logs(tenant_id, created_at);",
            "CREATE INDEX idx_audit_user ON audit_logs(user_id, created_at);"
        ]
        
        for idx_sql in indexes:
            cur.execute(idx_sql)
        
        conn.commit()
        
        # Insert sample data
        print("📦 Inserting sample data...")
        
        # Create demo tenants
        tenants = [
            ('00000000-0000-0000-0000-000000000001', 'TechCorp Inc.', 'techcorp.demo'),
            ('00000000-0000-0000-0000-000000000002', 'Marketing Agency', 'marketing.demo'),
            ('00000000-0000-0000-0000-000000000003', 'Startup XYZ', 'startup.demo')
        ]
        
        for tenant_id, name, domain in tenants:
            settings = json.dumps({
                "theme": "light",
                "timezone": "America/New_York",
                "date_format": "MM/DD/YYYY"
            })
            
            cur.execute("""
                INSERT INTO tenants (id, name, domain, settings) 
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (id) DO NOTHING;
            """, (tenant_id, name, domain, settings))
        
        conn.commit()
        
        # Create super admin user
        super_admin_id = '00000000-0000-0000-0000-000000000000'
        password_hash = bcrypt.hashpw(b'admin123', bcrypt.gensalt()).decode()
        
        cur.execute("""
            INSERT INTO users (id, tenant_id, email, password_hash, full_name, role, is_active, is_email_verified)
            VALUES (%s, %s, %s, %s, %s, %s, TRUE, TRUE)
            ON CONFLICT (email, tenant_id) DO NOTHING;
        """, (super_admin_id, tenants[0][0], 'superadmin@system', password_hash, 'System Administrator', 'super_admin'))
        
        conn.commit()
        
        # Create users for each tenant
        for tenant_idx, (tenant_id, tenant_name, _) in enumerate(tenants):
            users = [
                (f'admin@{tenant_name.lower().replace(" ", "")}.demo', 
                 f'{tenant_name} Admin', 
                 'tenant_admin',
                 'Management'),
                (f'lead@{tenant_name.lower().replace(" ", "")}.demo', 
                 f'Team Lead {tenant_idx + 1}', 
                 'team_lead',
                 'Engineering'),
                (f'developer@{tenant_name.lower().replace(" ", "")}.demo', 
                 f'Developer {tenant_idx + 1}', 
                 'user',
                 'Engineering'),
                (f'designer@{tenant_name.lower().replace(" ", "")}.demo', 
                 f'Designer {tenant_idx + 1}', 
                 'user',
                 'Design'),
                (f'tester@{tenant_name.lower().replace(" ", "")}.demo', 
                 f'Tester {tenant_idx + 1}', 
                 'user',
                 'QA')
            ]
            
            user_ids = []
            for email, name, role, department in users:
                user_id = str(uuid.uuid4())
                user_ids.append(user_id)
                
                settings = json.dumps({
                    "notifications": True,
                    "theme": "auto",
                    "language": "en"
                })
                
                cur.execute("""
                    INSERT INTO users (id, tenant_id, email, password_hash, full_name, role, department, settings, is_email_verified)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, TRUE)
                    ON CONFLICT (email, tenant_id) DO NOTHING;
                """, (user_id, tenant_id, email, password_hash, name, role, department, settings))
            
            conn.commit()
            
            # Create projects for each tenant
            projects = [
                ('Product Launch', 'Launch new AI features for Q1', '#4361ee', user_ids[0], user_ids[0:3]),
                ('Marketing Campaign', 'Digital marketing for new product', '#7209b7', user_ids[0], user_ids[1:4]),
                ('Mobile App', 'Develop cross-platform mobile app', '#10b981', user_ids[0], user_ids[2:5])
            ]
            
            project_ids = []
            for i, (name, description, color, created_by, team_members) in enumerate(projects, 1):
                project_id = str(uuid.uuid4())
                project_ids.append(project_id)
                
                start_date = datetime.now() - timedelta(days=30)
                end_date = datetime.now() + timedelta(days=30 + i*10)
                
                cur.execute("""
                    INSERT INTO projects (id, tenant_id, name, description, color, created_by, 
                                         start_date, end_date, tags)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """, (project_id, tenant_id, name, description, color, created_by, 
                      start_date.date(), end_date.date(), ['active', 'featured']))
                
                # Add project members with roles
                for member_idx, member_id in enumerate(team_members):
                    role = 'owner' if member_idx == 0 else 'team_lead' if member_idx == 1 else 'member'
                    cur.execute("""
                        INSERT INTO project_members (project_id, user_id, project_role)
                        VALUES (%s, %s, %s)
                    """, (project_id, member_id, role))
            
            conn.commit()
            
            # Create sample tasks with strict role-based assignments
            tasks = [
                ('Requirements Gathering', 'Gather and document requirements', 'high', 7, 8, 10, user_ids[2]),
                ('UI/UX Design', 'Design user interface and experience', 'high', 14, 20, 25, user_ids[3]),
                ('Frontend Development', 'Develop React components', 'medium', 21, 40, 45, user_ids[2]),
                ('Backend API', 'Create REST API endpoints', 'medium', 28, 30, 35, user_ids[2]),
                ('Testing', 'Perform unit and integration tests', 'medium', 35, 15, 20, user_ids[4]),
                ('Deployment', 'Deploy to production server', 'urgent', 42, 8, 10, user_ids[1])
            ]
            
            statuses = ['pending', 'in_progress', 'completed']
            
            for i, (title, description, priority, days_offset, est_hours, act_hours, assignee_id) in enumerate(tasks):
                task_id = str(uuid.uuid4())
                due_date = datetime.now() + timedelta(days=days_offset)
                status = statuses[i % 3]
                
                tags = []
                if priority == 'urgent':
                    tags.append('urgent')
                if i % 2 == 0:
                    tags.append('feature')
                
                cur.execute("""
                    INSERT INTO tasks (id, project_id, title, description, assignee_id, created_by, 
                                      status, priority, due_date, estimated_hours, actual_hours,
                                      tags, created_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW() - INTERVAL '%s days')
                """, (
                    task_id, project_ids[0], title, description, assignee_id, user_ids[0],
                    status, priority, due_date.date(), est_hours, act_hours, tags, days_offset
                ))
            
            conn.commit()
        
        print("\n" + "="*60)
        print("✅ STRICT ROLE-BASED DATABASE SETUP COMPLETE!")
        print("="*60)
        print("\n📋 SAMPLE DATA CREATED:")
        print(f"   Companies: {len(tenants)}")
        print(f"   Super Admin: superadmin@system / admin123")
        print(f"   Users per company: 5 (1 admin, 1 team lead, 3 users)")
        print(f"   Projects per company: {len(projects)}")
        print(f"   Tasks per company: {len(tasks)}")
        
        print("\n👥 STRICT RBAC DEMO CREDENTIALS (password: admin123):")
        print("   Super Admin: superadmin@system")
        print("   - Can only view/delete companies")
        print("\n   Tenant Admin (Company Head): admin@*.demo")
        print("   - Full company control")
        print("   - Can create/delete projects")
        print("   - Can add/promote users")
        print("   - Can assign/reassign any task")
        print("\n   Team Lead: lead@*.demo")
        print("   - Can only see assigned projects")
        print("   - Can manage tasks in their projects")
        print("   - Can assign tasks to project team")
        print("\n   User: developer@*.demo, designer@*.demo, tester@*.demo")
        print("   - Can only see assigned projects")
        print("   - Can only create/update/delete own tasks")
        print("   - Can view own workload only")
        
        print("\n🚀 NEXT STEPS:")
        print("   1. Run: python app.py")
        print("   2. Visit: http://localhost:5000")
        print("   3. Login with appropriate role credentials")
        print("="*60)
        
        cur.close()
        conn.close()
        return True
        
    except Exception as e:
        print(f"❌ Setup error: {e}")
        import traceback
        traceback.print_exc()
        return False

if __name__ == "__main__":
    setup_database()