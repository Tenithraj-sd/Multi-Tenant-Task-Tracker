// Enhanced JavaScript for fixed layout dashboard
document.addEventListener('DOMContentLoaded', function() {
    // Initialize tooltips
    const tooltips = document.querySelectorAll('[title]');
    tooltips.forEach(element => {
        element.addEventListener('mouseenter', showTooltip);
        element.addEventListener('mouseleave', hideTooltip);
    });
    
    // Handle form submissions with loading states
    const forms = document.querySelectorAll('form');
    forms.forEach(form => {
        form.addEventListener('submit', function(e) {
            const button = this.querySelector('button[type="submit"]');
            if (button) {
                const originalText = button.innerHTML;
                button.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Processing...';
                button.disabled = true;
                
                // Reset button after 5 seconds (in case of error)
                setTimeout(() => {
                    button.innerHTML = originalText;
                    button.disabled = false;
                }, 5000);
            }
        });
    });
    
    // Initialize date inputs with today's date as min
    const dateInputs = document.querySelectorAll('input[type="date"]');
    const today = new Date().toISOString().split('T')[0];
    dateInputs.forEach(input => {
        input.min = today;
    });
    
    // Initialize keyboard shortcuts
    initializeKeyboardShortcuts();
    
    // Initialize notifications
    initializeNotifications();
    
    // Initialize auto-refresh
    initializeAutoRefresh();
});

function showTooltip(e) {
    const tooltip = e.target.getAttribute('title');
    if (tooltip) {
        const tooltipEl = document.createElement('div');
        tooltipEl.className = 'custom-tooltip';
        tooltipEl.textContent = tooltip;
        document.body.appendChild(tooltipEl);
        
        const rect = e.target.getBoundingClientRect();
        tooltipEl.style.top = (rect.top - tooltipEl.offsetHeight - 10) + 'px';
        tooltipEl.style.left = (rect.left + rect.width / 2 - tooltipEl.offsetWidth / 2) + 'px';
        
        e.target.dataset.tooltipId = Date.now();
    }
}

function hideTooltip(e) {
    const tooltips = document.querySelectorAll('.custom-tooltip');
    tooltips.forEach(tooltip => tooltip.remove());
}

function initializeKeyboardShortcuts() {
    document.addEventListener('keydown', function(e) {
        // Ctrl/Cmd + / for search focus
        if ((e.ctrlKey || e.metaKey) && e.key === '/') {
            e.preventDefault();
            const searchInput = document.getElementById('task-search') || 
                               document.getElementById('search-tasks');
            if (searchInput) {
                searchInput.focus();
            }
        }
        
        // Ctrl/Cmd + N for new task
        if ((e.ctrlKey || e.metaKey) && e.key === 'n') {
            e.preventDefault();
            openTaskModal();
        }
        
        // Esc to close modals
        if (e.key === 'Escape') {
            closeAllModals();
        }
    });
}

function initializeAutoRefresh() {
    // Refresh dashboard every 5 minutes if user is active
    setInterval(() => {
        if (!document.hidden) {
            refreshData();
        }
    }, 300000);
}

function initializeNotifications() {
    // Check for notifications every 30 seconds
    setInterval(async () => {
        try {
            const response = await fetch('/api/notifications');
            if (response.ok) {
                const data = await response.json();
                if (data.notifications && data.notifications.length > 0) {
                    data.notifications.forEach(notification => {
                        if (!notification.read) {
                            showToast(notification.message, 'warning');
                        }
                    });
                }
            }
        } catch (error) {
            // Silently ignore errors
        }
    }, 30000);
}

// Add CSS for custom tooltips
const style = document.createElement('style');
style.textContent = `
    .custom-tooltip {
        position: fixed;
        background: rgba(0, 0, 0, 0.8);
        color: white;
        padding: 6px 12px;
        border-radius: 4px;
        font-size: 12px;
        z-index: 1000;
        pointer-events: none;
        white-space: nowrap;
        transform: translateY(-5px);
        opacity: 0;
        animation: tooltipFadeIn 0.2s forwards;
    }
    
    @keyframes tooltipFadeIn {
        to {
            opacity: 1;
            transform: translateY(0);
        }
    }
    
    .keyboard-shortcut {
        display: inline-block;
        background: var(--bg-tertiary);
        border: 1px solid var(--border);
        border-radius: 4px;
        padding: 2px 6px;
        font-size: 12px;
        font-family: monospace;
        margin-left: 8px;
        color: var(--text-light);
    }
`;
document.head.appendChild(style);

// Utility Functions
function formatDate(dateString) {
    if (!dateString) return 'No date';
    
    try {
        const date = new Date(dateString);
        const now = new Date();
        const diffTime = date - now;
        const diffDays = Math.ceil(diffTime / (1000 * 60 * 60 * 24));
        
        if (diffDays === 0) return 'Today';
        if (diffDays === 1) return 'Tomorrow';
        if (diffDays === -1) return 'Yesterday';
        if (diffDays < 0) return `${Math.abs(diffDays)} days ago`;
        if (diffDays <= 7) return `In ${diffDays} days`;
        
        return date.toLocaleDateString('en-US', {
            month: 'short',
            day: 'numeric',
            year: date.getFullYear() !== now.getFullYear() ? 'numeric' : undefined
        });
    } catch (e) {
        return 'Invalid date';
    }
}

function formatDateTime(dateString) {
    if (!dateString) return 'No date';
    
    try {
        const date = new Date(dateString);
        return date.toLocaleString('en-US', {
            month: 'short',
            day: 'numeric',
            hour: '2-digit',
            minute: '2-digit'
        });
    } catch (e) {
        return 'Invalid date';
    }
}

function debounce(func, wait) {
    let timeout;
    return function executedFunction(...args) {
        const later = () => {
            clearTimeout(timeout);
            func(...args);
        };
        clearTimeout(timeout);
        timeout = setTimeout(later, wait);
    };
}

function throttle(func, limit) {
    let inThrottle;
    return function() {
        const args = arguments;
        const context = this;
        if (!inThrottle) {
            func.apply(context, args);
            inThrottle = true;
            setTimeout(() => inThrottle = false, limit);
        }
    };
}

// Enhanced toast system
function showToast(message, type = 'info', duration = 3000) {
    const toast = document.createElement('div');
    toast.className = `toast ${type}`;
    toast.innerHTML = `
        <i class="fas fa-${getToastIcon(type)}"></i>
        <span>${message}</span>
        <button class="toast-close" onclick="this.parentElement.classList.remove('show')">
            <i class="fas fa-times"></i>
        </button>
    `;
    document.body.appendChild(toast);
    
    setTimeout(() => toast.classList.add('show'), 10);
    setTimeout(() => {
        toast.classList.remove('show');
        setTimeout(() => toast.remove(), 300);
    }, duration);
    
    // Add close button styles if not present
    if (!document.querySelector('#toast-styles')) {
        const toastStyle = document.createElement('style');
        toastStyle.id = 'toast-styles';
        toastStyle.textContent = `
            .toast-close {
                background: none;
                border: none;
                color: inherit;
                cursor: pointer;
                padding: 0;
                margin-left: 8px;
                opacity: 0.7;
                transition: opacity 0.2s;
            }
            
            .toast-close:hover {
                opacity: 1;
            }
        `;
        document.head.appendChild(toastStyle);
    }
}

function getToastIcon(type) {
    switch(type) {
        case 'success': return 'check-circle';
        case 'error': return 'exclamation-circle';
        case 'warning': return 'exclamation-triangle';
        case 'info': return 'info-circle';
        default: return 'info-circle';
    }
}

// Date utility functions
function getDaysBetween(date1, date2) {
    const oneDay = 24 * 60 * 60 * 1000;
    const firstDate = new Date(date1);
    const secondDate = new Date(date2);
    return Math.round(Math.abs((firstDate - secondDate) / oneDay));
}

function isToday(date) {
    const today = new Date();
    const checkDate = new Date(date);
    return checkDate.setHours(0,0,0,0) === today.setHours(0,0,0,0);
}

function isOverdue(date) {
    const today = new Date();
    const dueDate = new Date(date);
    return dueDate.setHours(0,0,0,0) < today.setHours(0,0,0,0);
}

// AJAX helper functions
async function fetchWithAuth(url, options = {}) {
    const defaultOptions = {
        headers: {
            'Content-Type': 'application/json',
            ...options.headers
        }
    };
    
    const response = await fetch(url, { ...defaultOptions, ...options });
    
    if (response.status === 401) {
        // Session expired, redirect to login
        window.location.href = '/login';
        throw new Error('Session expired');
    }
    
    return response;
}

// Loading state management
function showLoading() {
    document.body.classList.add('loading');
}

function hideLoading() {
    document.body.classList.remove('loading');
}

// Export utility functions for use in other scripts
window.appUtils = {
    formatDate,
    formatDateTime,
    debounce,
    throttle,
    showToast,
    getDaysBetween,
    isToday,
    isOverdue,
    fetchWithAuth,
    showLoading,
    hideLoading
};

// AI Chat Functions
async function sendAI() {
    const input = document.getElementById('chat-input');
    const message = input.value.trim();
    
    if (!message) {
        showToast('Please enter a message', 'warning');
        return;
    }
    
    const button = document.getElementById('send-button');
    const originalText = button.innerHTML;
    button.innerHTML = '<i class="fas fa-spinner fa-spin"></i>';
    button.disabled = true;
    
    try {
        const response = await fetch('/api/ai/chat', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ message: message })
        });
        
        const data = await response.json();
        
        if (data.success) {
            // Add user message to chat
            addChatMessage(message, 'user');
            
            // Add AI response to chat
            setTimeout(() => {
                addChatMessage(data.response, 'ai');
            }, 500);
            
            input.value = '';
        } else {
            showToast(data.error || 'Failed to get AI response', 'error');
        }
    } catch (error) {
        console.error('AI chat error:', error);
        showToast('Error communicating with AI', 'error');
    } finally {
        button.innerHTML = originalText;
        button.disabled = false;
        input.focus();
    }
}

function addChatMessage(message, sender) {
    const chatMessages = document.getElementById('chat-messages');
    if (!chatMessages) return;
    
    const messageDiv = document.createElement('div');
    messageDiv.className = `chat-message ${sender}`;
    messageDiv.innerHTML = `
        <div class="message-avatar">
            <i class="fas fa-${sender === 'user' ? 'user' : 'robot'}"></i>
        </div>
        <div class="message-content">
            <div class="message-sender">${sender === 'user' ? 'You' : 'AI Assistant'}</div>
            <div class="message-text">${message}</div>
            <div class="message-time">${new Date().toLocaleTimeString([], {hour: '2-digit', minute:'2-digit'})}</div>
        </div>
    `;
    
    chatMessages.appendChild(messageDiv);
    chatMessages.scrollTop = chatMessages.scrollHeight;
}

// Task drag and drop
function allowDrop(event) {
    event.preventDefault();
}

function drag(event) {
    event.dataTransfer.setData("text", event.target.dataset.taskId);
}

async function drop(event) {
    event.preventDefault();
    const taskId = event.dataTransfer.getData("text");
    const newStatus = event.target.closest('[data-status]')?.dataset.status;
    
    if (taskId && newStatus) {
        try {
            const response = await fetch(`/api/tasks/${taskId}`, {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ status: newStatus })
            });
            
            const data = await response.json();
            if (data.success) {
                showToast('Task status updated', 'success');
                refreshData();
            } else {
                showToast(data.error || 'Failed to update task', 'error');
            }
        } catch (error) {
            console.error('Error updating task status:', error);
            showToast('Error updating task', 'error');
        }
    }
}

// Initialize drag and drop
document.addEventListener('DOMContentLoaded', function() {
    const kanbanTasks = document.querySelectorAll('.kanban-tasks');
    kanbanTasks.forEach(column => {
        column.addEventListener('dragover', allowDrop);
        column.addEventListener('drop', drop);
    });
    
    // Make task cards draggable
    document.addEventListener('dragstart', function(e) {
        if (e.target.classList.contains('task-card')) {
            e.dataTransfer.setData("text", e.target.dataset.taskId);
        }
    });
});