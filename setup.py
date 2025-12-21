#!/usr/bin/env python3
"""
Database Setup Script for Smart AI Task Manager
Creates all tables and inserts demo data
"""

import psycopg2
from psycopg2.extras import RealDictCursor
import bcrypt
import uuid
import json
from datetime import datetime, timedelta
import os
import traceback
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")

def get_connection():
    """Get database connection"""
    try:
        conn = psycopg2.connect(DATABASE_URL, sslmode='require')
        return conn
    except Exception as e:
        print(f"Database connection error: {e}")
        raise

def setup_database():
    """Create all tables and insert demo data"""
    conn = None
    try:
        conn = get_connection()
        cur = conn.cursor()
        
        print("🚀 Starting database setup...")
        
        # ============ DROP TABLES (for clean setup) ============
        print("🗑️  Dropping existing tables...")
        drop_tables = [
            "DROP TABLE IF EXISTS ai_chat_history CASCADE;",
            "DROP TABLE IF EXISTS user_sessions CASCADE;",
            "DROP TABLE IF EXISTS tasks CASCADE;",
            "DROP TABLE IF EXISTS project_members CASCADE;",
            "DROP TABLE IF EXISTS projects CASCADE;",
            "DROP TABLE IF EXISTS users CASCADE;",
            "DROP TABLE IF EXISTS tenants CASCADE;"
        ]
        
        for drop_query in drop_tables:
            cur.execute(drop_query)
        
        print("✅ Tables dropped successfully")
        
        # ============ CREATE TABLES ============
        print("📝 Creating tables...")
        
        # Create tenants table (companies)
        cur.execute("""
            CREATE TABLE tenants (
                id VARCHAR(50) PRIMARY KEY,
                name VARCHAR(100) NOT NULL,
                domain VARCHAR(100) UNIQUE NOT NULL,
                settings JSONB DEFAULT '{}',
                is_active BOOLEAN DEFAULT TRUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)
        
        # Create users table
        cur.execute("""
            CREATE TABLE users (
                id VARCHAR(50) PRIMARY KEY,
                tenant_id VARCHAR(50) REFERENCES tenants(id) ON DELETE CASCADE,
                email VARCHAR(255) UNIQUE NOT NULL,
                password_hash VARCHAR(255) NOT NULL,
                full_name VARCHAR(100) NOT NULL,
                role VARCHAR(20) NOT NULL CHECK (role IN ('super_admin', 'tenant_admin', 'team_lead', 'user')),
                department VARCHAR(100),
                settings JSONB DEFAULT '{}',
                is_active BOOLEAN DEFAULT TRUE,
                is_email_verified BOOLEAN DEFAULT FALSE,
                last_login TIMESTAMP,
                login_count INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)
        
        # Create user_sessions table
        cur.execute("""
            CREATE TABLE user_sessions (
                id SERIAL PRIMARY KEY,
                user_id VARCHAR(50) REFERENCES users(id) ON DELETE CASCADE,
                session_token VARCHAR(255) UNIQUE NOT NULL,
                ip_address VARCHAR(50),
                user_agent TEXT,
                device_info JSONB,
                is_active BOOLEAN DEFAULT TRUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                last_activity TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                expires_at TIMESTAMP NOT NULL
            );
        """)
        
        # Create projects table - FIXED: Changed CHECK constraint to allow 'in_progress'
        cur.execute("""
            CREATE TABLE projects (
                id VARCHAR(50) PRIMARY KEY,
                tenant_id VARCHAR(50) REFERENCES tenants(id) ON DELETE CASCADE,
                name VARCHAR(100) NOT NULL,
                description TEXT,
                color VARCHAR(20) DEFAULT '#4361ee',
                status VARCHAR(20) DEFAULT 'active' CHECK (status IN ('active', 'in_progress', 'completed', 'on_hold', 'archived')),
                created_by VARCHAR(50) REFERENCES users(id),
                start_date DATE,
                end_date DATE,
                tags TEXT[] DEFAULT '{}',
                is_active BOOLEAN DEFAULT TRUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)
        
        # Create project_members table
        cur.execute("""
            CREATE TABLE project_members (
                id SERIAL PRIMARY KEY,
                project_id VARCHAR(50) REFERENCES projects(id) ON DELETE CASCADE,
                user_id VARCHAR(50) REFERENCES users(id) ON DELETE CASCADE,
                project_role VARCHAR(20) DEFAULT 'member' CHECK (project_role IN ('owner', 'team_lead', 'member')),
                joined_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(project_id, user_id)
            );
        """)
        
        # Create tasks table
        cur.execute("""
            CREATE TABLE tasks (
                id VARCHAR(50) PRIMARY KEY,
                project_id VARCHAR(50) REFERENCES projects(id) ON DELETE CASCADE,
                title VARCHAR(200) NOT NULL,
                description TEXT,
                assignee_id VARCHAR(50) REFERENCES users(id) ON DELETE SET NULL,
                created_by VARCHAR(50) REFERENCES users(id),
                due_date DATE,
                priority VARCHAR(20) DEFAULT 'medium' CHECK (priority IN ('low', 'medium', 'high', 'urgent')),
                status VARCHAR(20) DEFAULT 'pending' CHECK (status IN ('pending', 'in_progress', 'completed', 'blocked')),
                estimated_hours DECIMAL(5,2),
                tags TEXT[] DEFAULT '{}',
                completed_at TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)
        
        # Create ai_chat_history table
        cur.execute("""
            CREATE TABLE ai_chat_history (
                id SERIAL PRIMARY KEY,
                user_id VARCHAR(50) REFERENCES users(id) ON DELETE CASCADE,
                tenant_id VARCHAR(50) REFERENCES tenants(id) ON DELETE CASCADE,
                message TEXT NOT NULL,
                response TEXT NOT NULL,
                success BOOLEAN DEFAULT TRUE,
                error_message TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)
        
        # Create indexes for better performance
        print("📊 Creating indexes...")
        cur.execute("CREATE INDEX idx_users_tenant_id ON users(tenant_id);")
        cur.execute("CREATE INDEX idx_users_email ON users(email);")
        cur.execute("CREATE INDEX idx_users_role ON users(role);")
        cur.execute("CREATE INDEX idx_user_sessions_token ON user_sessions(session_token);")
        cur.execute("CREATE INDEX idx_user_sessions_user_id ON user_sessions(user_id);")
        cur.execute("CREATE INDEX idx_projects_tenant_id ON projects(tenant_id);")
        cur.execute("CREATE INDEX idx_projects_status ON projects(status);")
        cur.execute("CREATE INDEX idx_project_members_project ON project_members(project_id);")
        cur.execute("CREATE INDEX idx_project_members_user ON project_members(user_id);")
        cur.execute("CREATE INDEX idx_tasks_project_id ON tasks(project_id);")
        cur.execute("CREATE INDEX idx_tasks_assignee_id ON tasks(assignee_id);")
        cur.execute("CREATE INDEX idx_tasks_status ON tasks(status);")
        cur.execute("CREATE INDEX idx_tasks_due_date ON tasks(due_date);")
        cur.execute("CREATE INDEX idx_ai_chat_user_id ON ai_chat_history(user_id);")
        cur.execute("CREATE INDEX idx_ai_chat_created_at ON ai_chat_history(created_at);")
        
        conn.commit()
        print("✅ Tables created successfully")
        
        # ============ INSERT DEMO DATA ============
        print("🎮 Inserting demo data...")
        
        # Helper function for password hashing
        def hash_password(password):
            return bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
        
        # ============ CREATE SUPER ADMIN ============
        super_admin_id = str(uuid.uuid4())
        super_admin_email = "superadmin@taskmanager.com"
        super_admin_password = hash_password("Admin@123")
        
        # Insert super admin tenant (special tenant for super admin)
        super_tenant_id = str(uuid.uuid4())
        cur.execute("""
            INSERT INTO tenants (id, name, domain, settings) 
            VALUES (%s, %s, %s, %s)
        """, (
            super_tenant_id,
            "System Administration",
            "system-admin",
            json.dumps({"theme": "dark", "timezone": "UTC"})
        ))
        
        # Insert super admin user
        cur.execute("""
            INSERT INTO users (id, tenant_id, email, password_hash, full_name, role, is_email_verified, is_active)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """, (
            super_admin_id,
            super_tenant_id,
            super_admin_email,
            super_admin_password,
            "Super Administrator",
            "super_admin",
            True,
            True
        ))
        
        print(f"👑 Super Admin created: {super_admin_email} / Admin@123")
        
        # ============ CREATE DEMO COMPANY 1: TechCorp Solutions ============
        print("\n🏢 Creating demo company 1: TechCorp Solutions")
        
        techcorp_id = str(uuid.uuid4())
        cur.execute("""
            INSERT INTO tenants (id, name, domain, settings) 
            VALUES (%s, %s, %s, %s)
        """, (
            techcorp_id,
            "TechCorp Solutions",
            "techcorp",
            json.dumps({
                "theme": "light",
                "timezone": "America/New_York",
                "date_format": "MM/DD/YYYY",
                "allow_team_leads": True
            })
        ))
        
        # Create Tenant Admin
        tenant_admin_id = str(uuid.uuid4())
        tenant_admin_email = "admin@techcorp.demo"
        tenant_admin_password = hash_password("TechCorp@2024")
        
        cur.execute("""
            INSERT INTO users (id, tenant_id, email, password_hash, full_name, role, department, is_email_verified, is_active)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (
            tenant_admin_id,
            techcorp_id,
            tenant_admin_email,
            tenant_admin_password,
            "John TechAdmin",
            "tenant_admin",
            "Management",
            True,
            True
        ))
        
        print(f"   👔 Tenant Admin: {tenant_admin_email} / TechCorp@2024")
        
        # Create Team Lead 1
        team_lead1_id = str(uuid.uuid4())
        team_lead1_email = "sarah.lead@techcorp.demo"
        team_lead1_password = hash_password("Sarah@123")
        
        cur.execute("""
            INSERT INTO users (id, tenant_id, email, password_hash, full_name, role, department, is_email_verified, is_active)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (
            team_lead1_id,
            techcorp_id,
            team_lead1_email,
            team_lead1_password,
            "Sarah Johnson",
            "team_lead",
            "Development",
            True,
            True
        ))
        
        print(f"   👩‍💼 Team Lead 1: {team_lead1_email} / Sarah@123")
        
        # Create Team Lead 2
        team_lead2_id = str(uuid.uuid4())
        team_lead2_email = "mike.lead@techcorp.demo"
        team_lead2_password = hash_password("Mike@123")
        
        cur.execute("""
            INSERT INTO users (id, tenant_id, email, password_hash, full_name, role, department, is_email_verified, is_active)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (
            team_lead2_id,
            techcorp_id,
            team_lead2_email,
            team_lead2_password,
            "Mike Chen",
            "team_lead",
            "Design",
            True,
            True
        ))
        
        print(f"   👨‍💼 Team Lead 2: {team_lead2_email} / Mike@123")
        
        # Create Regular Users
        users_data = [
            ("alice.dev@techcorp.demo", "Alice@123", "Alice Smith", "user", "Development"),
            ("bob.dev@techcorp.demo", "Bob@123", "Bob Williams", "user", "Development"),
            ("charlie.design@techcorp.demo", "Charlie@123", "Charlie Brown", "user", "Design"),
            ("diana.qa@techcorp.demo", "Diana@123", "Diana Miller", "user", "QA"),
            ("eva.product@techcorp.demo", "Eva@123", "Eva Garcia", "user", "Product"),
            ("frank.support@techcorp.demo", "Frank@123", "Frank Wilson", "user", "Support")
        ]
        
        user_ids = []
        for email, password, full_name, role, department in users_data:
            user_id = str(uuid.uuid4())
            user_ids.append(user_id)
            cur.execute("""
                INSERT INTO users (id, tenant_id, email, password_hash, full_name, role, department, is_email_verified, is_active)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (
                user_id,
                techcorp_id,
                email,
                hash_password(password),
                full_name,
                role,
                department,
                True,
                True
            ))
            print(f"   👤 {role.title()}: {email} / {password}")
        
        # ============ CREATE PROJECTS FOR TECHCORP ============
        print("\n📁 Creating demo projects...")
        
        # Project 1: Mobile App Development
        project1_id = str(uuid.uuid4())
        cur.execute("""
            INSERT INTO projects (id, tenant_id, name, description, color, status, created_by, start_date, end_date, tags)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (
            project1_id,
            techcorp_id,
            "Mobile App Development",
            "Build a cross-platform mobile application for customer engagement",
            "#4361ee",
            "active",
            tenant_admin_id,
            datetime.now().date(),
            (datetime.now() + timedelta(days=60)).date(),
            ['mobile', 'react-native', 'development', 'urgent']
        ))
        
        # Add project members for Project 1
        project1_members = [team_lead1_id, user_ids[0], user_ids[1], user_ids[4]]  # Team lead + 2 devs + product
        for i, member_id in enumerate(project1_members):
            role = 'team_lead' if member_id == team_lead1_id else 'member'
            cur.execute("""
                INSERT INTO project_members (project_id, user_id, project_role)
                VALUES (%s, %s, %s)
            """, (project1_id, member_id, role))
        
        # Project 2: Website Redesign
        project2_id = str(uuid.uuid4())
        cur.execute("""
            INSERT INTO projects (id, tenant_id, name, description, color, status, created_by, start_date, end_date, tags)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (
            project2_id,
            techcorp_id,
            "Website Redesign",
            "Complete overhaul of company website with modern design",
            "#f72585",
            "active",
            tenant_admin_id,
            datetime.now().date(),
            (datetime.now() + timedelta(days=45)).date(),
            ['website', 'design', 'frontend', 'ui/ux']
        ))
        
        # Add project members for Project 2
        project2_members = [team_lead2_id, user_ids[2], user_ids[3]]  # Team lead + designer + QA
        for i, member_id in enumerate(project2_members):
            role = 'team_lead' if member_id == team_lead2_id else 'member'
            cur.execute("""
                INSERT INTO project_members (project_id, user_id, project_role)
                VALUES (%s, %s, %s)
            """, (project2_id, member_id, role))
        
        # Project 3: Customer Support Portal - FIXED: Changed status from 'in_progress' to 'active'
        project3_id = str(uuid.uuid4())
        cur.execute("""
            INSERT INTO projects (id, tenant_id, name, description, color, status, created_by, start_date, end_date, tags)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (
            project3_id,
            techcorp_id,
            "Customer Support Portal",
            "Internal portal for customer support team to manage tickets",
            "#4cc9f0",
            "active",  # Changed from 'in_progress' to 'active'
            tenant_admin_id,
            (datetime.now() - timedelta(days=30)).date(),
            (datetime.now() + timedelta(days=30)).date(),
            ['support', 'internal', 'portal', 'backend']
        ))
        
        # Add project members for Project 3
        project3_members = [team_lead1_id, user_ids[0], user_ids[5]]  # Team lead + dev + support
        for i, member_id in enumerate(project3_members):
            role = 'team_lead' if member_id == team_lead1_id else 'member'
            cur.execute("""
                INSERT INTO project_members (project_id, user_id, project_role)
                VALUES (%s, %s, %s)
            """, (project3_id, member_id, role))
        
        print(f"   ✅ Created 3 projects with team members")
        
        # ============ CREATE TASKS FOR PROJECTS ============
        print("\n✅ Creating demo tasks...")
        
        # Tasks for Project 1 (Mobile App)
        tasks_project1 = [
            ("Design App UI Mockups", "Create initial design mockups for main screens", user_ids[2], team_lead1_id, "high", "completed"),
            ("Setup React Native Environment", "Configure development environment for all team members", user_ids[0], team_lead1_id, "medium", "completed"),
            ("Implement Login Screen", "Create login and registration screens with validation", user_ids[0], team_lead1_id, "high", "in_progress"),
            ("API Integration", "Connect mobile app to backend APIs", user_ids[1], team_lead1_id, "high", "pending"),
            ("Push Notifications", "Implement push notification system", user_ids[1], team_lead1_id, "medium", "pending"),
            ("App Store Deployment", "Prepare app for App Store and Play Store submission", user_ids[0], team_lead1_id, "low", "pending")
        ]
        
        for i, (title, description, assignee_id, created_by, priority, status) in enumerate(tasks_project1):
            task_id = str(uuid.uuid4())
            due_date = (datetime.now() + timedelta(days=5 + i*2)).date()
            cur.execute("""
                INSERT INTO tasks (id, project_id, title, description, assignee_id, created_by, due_date, priority, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (
                task_id,
                project1_id,
                title,
                description,
                assignee_id,
                created_by,
                due_date,
                priority,
                status
            ))
        
        # Tasks for Project 2 (Website Redesign)
        tasks_project2 = [
            ("Homepage Wireframes", "Create wireframes for new homepage design", user_ids[2], team_lead2_id, "high", "completed"),
            ("Color Scheme Selection", "Choose new color palette for website", user_ids[2], team_lead2_id, "medium", "completed"),
            ("Responsive Design Testing", "Test design on different screen sizes", user_ids[3], team_lead2_id, "high", "in_progress"),
            ("Content Migration", "Migrate existing content to new design", user_ids[4], team_lead2_id, "medium", "pending"),
            ("SEO Optimization", "Optimize new website for search engines", user_ids[2], team_lead2_id, "low", "pending")
        ]
        
        for i, (title, description, assignee_id, created_by, priority, status) in enumerate(tasks_project2):
            task_id = str(uuid.uuid4())
            due_date = (datetime.now() + timedelta(days=3 + i*3)).date()
            cur.execute("""
                INSERT INTO tasks (id, project_id, title, description, assignee_id, created_by, due_date, priority, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (
                task_id,
                project2_id,
                title,
                description,
                assignee_id,
                created_by,
                due_date,
                priority,
                status
            ))
        
        # Tasks for Project 3 (Support Portal)
        tasks_project3 = [
            ("Database Schema Design", "Design database structure for support tickets", user_ids[0], team_lead1_id, "high", "completed"),
            ("User Authentication", "Implement login system for support agents", user_ids[0], team_lead1_id, "high", "in_progress"),
            ("Ticket Management UI", "Create interface for managing support tickets", user_ids[1], team_lead1_id, "medium", "in_progress"),
            ("Email Integration", "Connect portal to email system for ticket creation", user_ids[5], team_lead1_id, "medium", "pending"),
            ("Reporting Dashboard", "Create analytics dashboard for support metrics", user_ids[4], team_lead1_id, "low", "pending")
        ]
        
        for i, (title, description, assignee_id, created_by, priority, status) in enumerate(tasks_project3):
            task_id = str(uuid.uuid4())
            due_date = (datetime.now() + timedelta(days=7 + i*4)).date()
            cur.execute("""
                INSERT INTO tasks (id, project_id, title, description, assignee_id, created_by, due_date, priority, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (
                task_id,
                project3_id,
                title,
                description,
                assignee_id,
                created_by,
                due_date,
                priority,
                status
            ))
        
        print(f"   ✅ Created {len(tasks_project1) + len(tasks_project2) + len(tasks_project3)} demo tasks")
        
        # ============ CREATE DEMO COMPANY 2: Marketing Agency ============
        print("\n🏢 Creating demo company 2: Marketing Agency")
        
        marketing_id = str(uuid.uuid4())
        cur.execute("""
            INSERT INTO tenants (id, name, domain, settings) 
            VALUES (%s, %s, %s, %s)
        """, (
            marketing_id,
            "Creative Marketing Agency",
            "marketing-agency",
            json.dumps({
                "theme": "dark",
                "timezone": "America/Los_Angeles",
                "date_format": "DD/MM/YYYY",
                "allow_team_leads": True
            })
        ))
        
        # Create Tenant Admin for Marketing Agency
        marketing_admin_id = str(uuid.uuid4())
        marketing_admin_email = "admin@marketingagency.demo"
        marketing_admin_password = hash_password("Marketing@2024")
        
        cur.execute("""
            INSERT INTO users (id, tenant_id, email, password_hash, full_name, role, department, is_email_verified, is_active)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (
            marketing_admin_id,
            marketing_id,
            marketing_admin_email,
            marketing_admin_password,
            "Emma Marketing",
            "tenant_admin",
            "Management",
            True,
            True
        ))
        
        print(f"   👔 Tenant Admin: {marketing_admin_email} / Marketing@2024")
        
        # Create a team lead for marketing
        marketing_team_lead_id = str(uuid.uuid4())
        marketing_team_lead_email = "david.lead@marketing.demo"
        marketing_team_lead_password = hash_password("David@123")
        
        cur.execute("""
            INSERT INTO users (id, tenant_id, email, password_hash, full_name, role, department, is_email_verified, is_active)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (
            marketing_team_lead_id,
            marketing_id,
            marketing_team_lead_email,
            marketing_team_lead_password,
            "David Campaign",
            "team_lead",
            "Marketing",
            True,
            True
        ))
        
        print(f"   👨‍💼 Team Lead: {marketing_team_lead_email} / David@123")
        
        # Create 2 users for marketing
        marketing_users = [
            ("lisa.content@marketing.demo", "Lisa@123", "Lisa Writer", "user", "Content"),
            ("tom.social@marketing.demo", "Tom@123", "Tom Social", "user", "Social Media")
        ]
        
        marketing_user_ids = []
        for email, password, full_name, role, department in marketing_users:
            user_id = str(uuid.uuid4())
            marketing_user_ids.append(user_id)
            cur.execute("""
                INSERT INTO users (id, tenant_id, email, password_hash, full_name, role, department, is_email_verified, is_active)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (
                user_id,
                marketing_id,
                email,
                hash_password(password),
                full_name,
                role,
                department,
                True,
                True
            ))
            print(f"   👤 {role.title()}: {email} / {password}")
        
        # Create a project for marketing
        marketing_project_id = str(uuid.uuid4())
        cur.execute("""
            INSERT INTO projects (id, tenant_id, name, description, color, status, created_by, start_date, end_date, tags)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (
            marketing_project_id,
            marketing_id,
            "TechCorp Product Launch Campaign",
            "Complete social media and content marketing campaign for TechCorp's new product launch",
            "#7209b7",
            "active",
            marketing_admin_id,
            datetime.now().date(),
            (datetime.now() + timedelta(days=30)).date(),
            ['marketing', 'campaign', 'social-media', 'product-launch']
        ))
        
        # Add project members
        marketing_members = [marketing_team_lead_id] + marketing_user_ids
        for i, member_id in enumerate(marketing_members):
            role = 'team_lead' if member_id == marketing_team_lead_id else 'member'
            cur.execute("""
                INSERT INTO project_members (project_id, user_id, project_role)
                VALUES (%s, %s, %s)
            """, (marketing_project_id, member_id, role))
        
        # Create tasks for marketing project
        marketing_tasks = [
            ("Content Strategy Document", "Create comprehensive content strategy for the campaign", marketing_user_ids[0], marketing_team_lead_id, "high", "completed"),
            ("Social Media Calendar", "Plan and schedule social media posts for 4 weeks", marketing_user_ids[1], marketing_team_lead_id, "high", "in_progress"),
            ("Blog Posts Creation", "Write 8 blog posts about the product features", marketing_user_ids[0], marketing_team_lead_id, "medium", "in_progress"),
            ("Influencer Outreach", "Identify and contact influencers for partnerships", marketing_user_ids[1], marketing_team_lead_id, "medium", "pending"),
            ("Campaign Analytics Setup", "Set up tracking and analytics for campaign performance", marketing_user_ids[0], marketing_team_lead_id, "low", "pending")
        ]
        
        for i, (title, description, assignee_id, created_by, priority, status) in enumerate(marketing_tasks):
            task_id = str(uuid.uuid4())
            due_date = (datetime.now() + timedelta(days=5 + i*5)).date()
            cur.execute("""
                INSERT INTO tasks (id, project_id, title, description, assignee_id, created_by, due_date, priority, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (
                task_id,
                marketing_project_id,
                title,
                description,
                assignee_id,
                created_by,
                due_date,
                priority,
                status
            ))
        
        conn.commit()
        
        # ============ SUMMARY ============
        print("\n" + "="*60)
        print("🎉 DATABASE SETUP COMPLETE!")
        print("="*60)
        print("\n📊 DATABASE STATISTICS:")
        cur.execute("SELECT COUNT(*) FROM tenants;")
        tenant_count = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM users;")
        user_count = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM projects;")
        project_count = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM tasks;")
        task_count = cur.fetchone()[0]
        
        print(f"   • Companies (Tenants): {tenant_count}")
        print(f"   • Total Users: {user_count}")
        print(f"   • Projects: {project_count}")
        print(f"   • Tasks: {task_count}")
        
        print("\n🔑 LOGIN CREDENTIALS:")
        print("="*60)
        print("👑 SUPER ADMIN:")
        print(f"   Email: {super_admin_email}")
        print(f"   Password: Admin@123")
        print(f"   Role: Super Admin (Can view/delete companies only)")
        
        print("\n🏢 TECHCORP SOLUTIONS (Company 1):")
        print(f"   👔 Tenant Admin: {tenant_admin_email} / TechCorp@2024")
        print(f"   👩‍💼 Team Lead 1: {team_lead1_email} / Sarah@123")
        print(f"   👨‍💼 Team Lead 2: {team_lead2_email} / Mike@123")
        print(f"   👤 Regular User: alice.dev@techcorp.demo / Alice@123")
        print(f"   👤 Regular User: bob.dev@techcorp.demo / Bob@123")
        
        print("\n🏢 CREATIVE MARKETING AGENCY (Company 2):")
        print(f"   👔 Tenant Admin: {marketing_admin_email} / Marketing@2024")
        print(f"   👨‍💼 Team Lead: {marketing_team_lead_email} / David@123")
        print(f"   👤 Content Creator: lisa.content@marketing.demo / Lisa@123")
        print(f"   👤 Social Media: tom.social@marketing.demo / Tom@123")
        
        print("\n🌐 ACCESS LINKS:")
        print("="*60)
        print("   • Login Page: http://localhost:5000/login")
        print("   • Create New Company: http://localhost:5000/create-company")
        print("   • Dashboard: http://localhost:5000/dashboard")
        
        print("\n🚀 Ready to use! Run: python app.py")
        print("="*60)
        
        # Close connection
        cur.close()
        conn.close()
        
        return True
        
    except Exception as e:
        print(f"❌ Error during database setup: {e}")
        traceback.print_exc()
        if conn:
            conn.rollback()
            conn.close()
        return False

def verify_database():
    """Verify database structure and data"""
    try:
        conn = get_connection()
        cur = conn.cursor()
        
        print("\n🔍 Verifying database structure...")
        
        # Check tables
        cur.execute("""
            SELECT table_name 
            FROM information_schema.tables 
            WHERE table_schema = 'public'
            ORDER BY table_name;
        """)
        tables = cur.fetchall()
        print(f"✅ Tables found: {len(tables)}")
        for table in tables:
            print(f"   - {table[0]}")
        
        # Count records
        cur.execute("SELECT COUNT(*) FROM tenants;")
        tenant_count = cur.fetchone()[0]
        
        cur.execute("SELECT COUNT(*) FROM users;")
        user_count = cur.fetchone()[0]
        
        cur.execute("SELECT COUNT(*) FROM projects;")
        project_count = cur.fetchone()[0]
        
        cur.execute("SELECT COUNT(*) FROM tasks;")
        task_count = cur.fetchone()[0]
        
        print(f"\n📊 Data counts:")
        print(f"   • Companies: {tenant_count}")
        print(f"   • Users: {user_count}")
        print(f"   • Projects: {project_count}")
        print(f"   • Tasks: {task_count}")
        
        # Show some sample data
        print("\n👥 Sample Users by Role:")
        cur.execute("""
            SELECT role, COUNT(*) as count 
            FROM users 
            GROUP BY role 
            ORDER BY role;
        """)
        for role, count in cur.fetchall():
            print(f"   • {role}: {count}")
        
        cur.close()
        conn.close()
        
        return True
        
    except Exception as e:
        print(f"❌ Verification error: {e}")
        return False

if __name__ == "__main__":
    
    print("="*60)
    print("SMART AI TASK MANAGER - DATABASE SETUP")
    print("="*60)
    
    # Check if DATABASE_URL is set
    if not DATABASE_URL:
        print("❌ Error: DATABASE_URL not found in .env file")
        print("   Please create a .env file with your database connection string")
        exit(1)
    
    # Run setup
    success = setup_database()
    
    if success:
        # Verify the setup
        verify_database()
        
        print("\n✅ Setup completed successfully!")
        print("🎮 Demo data has been inserted.")
        print("🚀 You can now start the application with: python app.py")
    else:
        print("\n❌ Setup failed. Please check the error messages above.")