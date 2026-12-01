// Vanilla JavaScript controller for the ExpenseWise AI Financial Assistant drawer
document.addEventListener('DOMContentLoaded', function () {
    const openBtn = document.getElementById('chat-open-btn');
    const closeBtn = document.getElementById('chat-close-btn');
    const clearBtn = document.getElementById('chat-clear-btn');
    const backdrop = document.getElementById('chat-drawer-backdrop');
    const drawer = document.getElementById('chat-drawer');
    const messagesEl = document.getElementById('chat-messages');
    const emptyStateEl = document.getElementById('chat-empty-state');
    const loadingEl = document.getElementById('chat-loading');
    const errorEl = document.getElementById('chat-error');
    const errorTextEl = document.getElementById('chat-error-text');
    const chatForm = document.getElementById('chat-form');
    const chatInput = document.getElementById('chat-input');
    const sendBtn = document.getElementById('chat-send-btn');

    if (!openBtn || !drawer || !chatForm) return;

    let historyLoaded = false;
    let isSubmitting = false;

    function getCsrfToken() {
        const tokenInput = chatForm.querySelector('input[name="csrfmiddlewaretoken"]');
        return tokenInput ? tokenInput.value : '';
    }

    function showError(msg) {
        if (!errorEl || !errorTextEl) return;
        errorTextEl.textContent = msg;
        errorEl.classList.remove('hidden');
    }

    function hideError() {
        if (errorEl) errorEl.classList.add('hidden');
    }

    function scrollToBottom() {
        if (messagesEl) {
            messagesEl.scrollTop = messagesEl.scrollHeight;
        }
    }

    function appendFormattedText(container, text) {
        // Safely render **bold** spans without innerHTML injection
        const lines = String(text || '').split('\n');
        lines.forEach(function (line, lineIdx) {
            const parts = line.split(/(\*\*[^*]+\*\*)/g);
            parts.forEach(function (part) {
                if (part.startsWith('**') && part.endsWith('**') && part.length > 4) {
                    const strong = document.createElement('strong');
                    strong.className = 'font-bold';
                    strong.textContent = part.slice(2, -2);
                    container.appendChild(strong);
                } else if (part) {
                    container.appendChild(document.createTextNode(part));
                }
            });
            if (lineIdx < lines.length - 1) {
                container.appendChild(document.createElement('br'));
            }
        });
    }

    function appendMessageBubble(role, content, notice) {
        if (emptyStateEl) {
            emptyStateEl.classList.add('hidden');
        }

        const wrapper = document.createElement('div');
        wrapper.className = role === 'user' ? 'flex justify-end' : 'flex flex-col items-start space-y-1';

        const bubble = document.createElement('div');
        if (role === 'user') {
            bubble.className = 'max-w-[85%] px-3.5 py-2.5 rounded-2xl rounded-br-xs bg-slate-900 text-white text-xs leading-relaxed break-words shadow-2xs';
            bubble.textContent = content;
        } else {
            bubble.className = 'max-w-[90%] px-3.5 py-2.5 rounded-2xl rounded-bl-xs bg-slate-100 text-slate-800 text-xs leading-relaxed break-words border border-slate-200/70';
            appendFormattedText(bubble, content);
        }
        wrapper.appendChild(bubble);

        if (notice && role === 'assistant') {
            const note = document.createElement('span');
            note.className = 'text-[10px] text-slate-400 px-1';
            note.textContent = notice;
            wrapper.appendChild(note);
        }

        messagesEl.appendChild(wrapper);
        scrollToBottom();
    }

    function renderHistory(history) {
        const children = Array.from(messagesEl.children);
        children.forEach(function (child) {
            if (child.id !== 'chat-empty-state') {
                child.remove();
            }
        });

        if (!history || history.length === 0) {
            if (emptyStateEl) emptyStateEl.classList.remove('hidden');
            return;
        }

        history.forEach(function (item) {
            appendMessageBubble(item.role, item.content, item.notice);
        });
    }

    async function loadHistoryIfNeeded() {
        if (historyLoaded) return;
        try {
            const resp = await fetch('/api/chat/', {
                method: 'GET',
                credentials: 'same-origin',
                headers: { 'Accept': 'application/json' },
            });
            if (resp.ok) {
                const data = await resp.json();
                renderHistory(data.history || []);
                historyLoaded = true;
            }
        } catch (err) {
            // Silently ignore initial history fetch error
        }
    }

    function openDrawer() {
        backdrop.classList.remove('hidden');
        drawer.classList.remove('hidden');
        document.body.style.overflow = 'hidden';
        loadHistoryIfNeeded();
        setTimeout(function () {
            if (chatInput) chatInput.focus();
            scrollToBottom();
        }, 50);
    }

    function closeDrawer() {
        backdrop.classList.add('hidden');
        drawer.classList.add('hidden');
        document.body.style.overflow = '';
    }

    async function sendMessage(text) {
        const trimmed = (text || '').trim();
        if (!trimmed || isSubmitting) {
            if (!trimmed) showError('Please enter a question before sending.');
            return;
        }

        hideError();
        isSubmitting = true;
        sendBtn.disabled = true;
        appendMessageBubble('user', trimmed);
        chatInput.value = '';
        loadingEl.classList.remove('hidden');
        scrollToBottom();

        try {
            const resp = await fetch('/api/chat/', {
                method: 'POST',
                credentials: 'same-origin',
                headers: {
                    'Content-Type': 'application/json',
                    'Accept': 'application/json',
                    'X-CSRFToken': getCsrfToken(),
                },
                body: JSON.stringify({ message: trimmed }),
            });

            const data = await resp.json().catch(function () { return {}; });
            if (!resp.ok) {
                showError(data.error || 'Could not process your question right now. Please try again.');
            } else {
                appendMessageBubble('assistant', data.reply, data.notice);
            }
        } catch (err) {
            showError('Network error while contacting the assistant. Please check your connection.');
        } finally {
            loadingEl.classList.add('hidden');
            isSubmitting = false;
            sendBtn.disabled = false;
            if (chatInput) chatInput.focus();
        }
    }

    openBtn.addEventListener('click', openDrawer);
    if (closeBtn) closeBtn.addEventListener('click', closeDrawer);
    if (backdrop) backdrop.addEventListener('click', closeDrawer);

    document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && !drawer.classList.contains('hidden')) {
            closeDrawer();
        }
    });

    chatForm.addEventListener('submit', function (e) {
        e.preventDefault();
        sendMessage(chatInput.value);
    });

    const suggestionButtons = document.querySelectorAll('.chat-suggestion');
    suggestionButtons.forEach(function (btn) {
        btn.addEventListener('click', function () {
            sendMessage(btn.textContent);
        });
    });

    if (clearBtn) {
        clearBtn.addEventListener('click', async function () {
            if (isSubmitting) return;
            hideError();
            try {
                const resp = await fetch('/api/chat/clear/', {
                    method: 'POST',
                    credentials: 'same-origin',
                    headers: {
                        'Accept': 'application/json',
                        'X-CSRFToken': getCsrfToken(),
                    },
                });
                if (resp.ok) {
                    renderHistory([]);
                } else {
                    showError('Unable to clear conversation right now.');
                }
            } catch (err) {
                showError('Unable to clear conversation right now.');
            }
        });
    }
});
