// Vanilla JavaScript controller for the ExpenseWise AI Financial Assistant drawer
// Includes 3D dotted Thinking Orb animation, 3-second minimum thinking delay, and word-by-word reveal.
document.addEventListener('DOMContentLoaded', function () {
    const openBtn = document.getElementById('chat-open-btn');
    const closeBtn = document.getElementById('chat-close-btn');
    const clearBtn = document.getElementById('chat-clear-btn');
    const backdrop = document.getElementById('chat-drawer-backdrop');
    const drawer = document.getElementById('chat-drawer');
    const messagesEl = document.getElementById('chat-messages');
    const emptyStateEl = document.getElementById('chat-empty-state');
    const orbStageEl = document.getElementById('chat-orb-stage');
    const orbCanvas = document.getElementById('chat-orb-canvas');
    const orbPulseEl = document.getElementById('chat-orb-pulse');
    const orbLabelEl = document.getElementById('chat-orb-label');
    const orbLabelTextEl = document.getElementById('chat-orb-label-text');
    const orbDotsEl = document.getElementById('chat-orb-dots');
    const errorEl = document.getElementById('chat-error');
    const errorTextEl = document.getElementById('chat-error-text');
    const chatForm = document.getElementById('chat-form');
    const chatInput = document.getElementById('chat-input');
    const sendBtn = document.getElementById('chat-send-btn');

    if (!openBtn || !drawer || !chatForm) return;

    const QUICK_THINK_MS = 0;   // < 2 words (1 word): quick response with no forced delay
    const MIN_THINK_MS = 5000;  // 2+ words (including 3-4 words and 5+ words): minimum 5 seconds delay
    const THINK_LABELS = ['Ambani', 'Adani', 'Birla', 'Hmm...', 'RBI', 'Malya', 'RCB'];
    const prefersReducedMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    let historyLoaded = false;
    let isSubmitting = false;

    /* ── 3D Dotted Canvas Orb (ported from MorphOrb) ───────────────────────── */
    function createChatOrb(canvas) {
        if (!canvas) {
            return { start() {}, resolve() {}, stop() {}, setProg() {} };
        }
        const ctx = canvas.getContext('2d');
        if (!ctx) {
            return { start() {}, resolve() {}, stop() {}, setProg() {} };
        }

        const CANVAS_SIZE = 132;
        const ORB_R = 44;
        const RINGS = 16;
        const TAU = Math.PI * 2;
        const clamp01 = (v) => (v < 0 ? 0 : v > 1 ? 1 : v);
        const lerp = (a, b, t) => a + (b - a) * t;
        const easeOut = (t) => 1 - Math.pow(1 - t, 3);

        function mulberry32(seed) {
            let a = seed;
            return function () {
                a |= 0;
                a = (a + 0x6d2b79f5) | 0;
                let t = Math.imul(a ^ (a >>> 15), 1 | a);
                t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
                return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
            };
        }

        const rand = mulberry32(7);
        const dots = [];
        for (let k = 0; k < RINGS; k++) {
            const y = 1 - ((k + 0.5) / RINGS) * 2;
            const r = Math.sqrt(1 - y * y);
            const m = Math.max(4, Math.round(30 * r));
            for (let j = 0; j < m; j++) {
                const a = (j / m) * TAU + k * 0.35;
                dots.push({ x: Math.cos(a) * r, y: y, z: Math.sin(a) * r, u: (1 - y) / 2, seed: rand() * 6.283 });
            }
        }
        const N = dots.length;
        const DX = Float32Array.from(dots, (d) => d.x);
        const DY = Float32Array.from(dots, (d) => d.y);
        const DZ = Float32Array.from(dots, (d) => d.z);
        const DU = Float32Array.from(dots, (d) => d.u);
        const DS = Float32Array.from(dots, (d) => d.seed);

        const G_STEPS = 24;
        const A_STEPS = 48;
        const COLORS = [];
        for (let gi = 0; gi <= G_STEPS; gi++) {
            const g = gi / G_STEPS;
            const r = Math.round(lerp(235, 52, g));
            const gg = Math.round(lerp(235, 211, g));
            const b = Math.round(lerp(235, 153, g));
            for (let ai = 0; ai <= A_STEPS; ai++) {
                COLORS.push('rgba(' + r + ',' + gg + ',' + b + ',' + (ai / A_STEPS).toFixed(3) + ')');
            }
        }

        const lit = new Float32Array(N);
        const SX = new Float32Array(N);
        const SY = new Float32Array(N);
        const SR = new Float32Array(N);
        const SD = new Float32Array(N);
        const SC = new Int16Array(N);
        const pw = [1, 0, 0, 0];

        const dpr = Math.min(2, window.devicePixelRatio || 1);
        canvas.width = Math.round(CANVAS_SIZE * dpr);
        canvas.height = Math.round(CANVAS_SIZE * dpr);
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

        const S = 0.6;
        const CP = Math.cos(0.35);
        const SP = Math.sin(0.35);
        const C0 = CANVAS_SIZE / 2;

        let running = false;
        let raf = 0;
        let last = 0;
        let time = 0;
        let startTs = 0;
        let resolveStartTs = 0;
        let resolving = false;
        let prog = 0;
        let rot = 0;

        function draw(dt) {
            ctx.clearRect(0, 0, CANVAS_SIZE, CANVAS_SIZE);
            time += dt;
            const elapsed = performance.now() - startTs;
            const assembleK = clamp01(elapsed / 650);
            const pop = assembleK < 0.55 ? lerp(1, 1.06, assembleK / 0.55) : lerp(1.06, 1, (assembleK - 0.55) / 0.45);
            const spin = resolving ? 0.35 : 0.9;
            rot += spin * dt;

            let sweep = 0;
            let floor = 0;
            let gain = 1;
            let rad = 0;
            if (resolving) {
                const rp = clamp01((performance.now() - resolveStartTs) / 480);
                sweep = rp;
                floor = 0.9 * rp;
                gain = 1 - rp;
                rad = 0.14 * rp;
            }

            const cyw = Math.cos(rot);
            const syw = Math.sin(rot);
            const stepW = dt / 0.35;
            for (let q = 0; q < 4; q++) {
                const d = (q === prog ? 1 : 0) - pw[q];
                pw[q] += Math.abs(d) <= stepW ? d : (d > 0 ? stepW : -stepW);
            }

            const decay = Math.exp(-dt / 0.5);
            const h0 = (time * 300) % N;
            const h3 = (time * 480) % N;
            const a1 = time * 0.8;
            const b1 = Math.sin(time * 0.5) * 0.9;
            const f1x = Math.cos(b1) * Math.cos(a1), f1y = Math.sin(b1), f1z = Math.cos(b1) * Math.sin(a1);
            const a2 = time * 0.55 + 2.1;
            const b2 = Math.cos(time * 0.42) * 0.9;
            const f2x = Math.cos(b2) * Math.cos(a2), f2y = Math.sin(b2), f2z = Math.cos(b2) * Math.sin(a2);
            const lat = Math.sin(time * 2.2);

            for (let n = 0; n < N; n++) {
                const dx = DX[n], dy = DY[n], dz = DZ[n], u = DU[n];
                let pulse = 0;
                if (pw[0] > 0.001) {
                    let dd = Math.abs(n - h0); if (dd > N - dd) dd = N - dd;
                    const v = Math.max(0, 1 - dd / 16);
                    pulse = Math.max(pulse, v * v * pw[0]);
                }
                if (pw[1] > 0.001) {
                    const v1 = Math.max(0, (dx * f1x + dy * f1y + dz * f1z - 0.72) / 0.28);
                    const v2 = Math.max(0, (dx * f2x + dy * f2y + dz * f2z - 0.72) / 0.28);
                    const v = Math.max(v1, v2);
                    pulse = Math.max(pulse, v * v * pw[1]);
                }
                if (pw[2] > 0.001) {
                    const e = dy - lat;
                    const v = Math.max(0, 1 - (e * e) / 0.02);
                    pulse = Math.max(pulse, v * v * pw[2]);
                }
                if (pw[3] > 0.001) {
                    let dd = Math.abs(n - h3); if (dd > N - dd) dd = N - dd;
                    const v = Math.max(0, 1 - dd / 22);
                    pulse = Math.max(pulse, v * v * pw[3]);
                }
                const l = Math.max(lit[n] * decay, pulse * gain);
                lit[n] = l;

                const ki = clamp01(assembleK * (1 + S) - S * u);
                if (ki <= 0.001) { SC[n] = -1; continue; }
                const eo = easeOut(ki);
                const kk = eo * pop;

                const x1 = dx * cyw + dz * syw;
                const z1 = -dx * syw + dz * cyw;
                const y2 = dy * CP - z1 * SP;
                const z2 = dy * SP + z1 * CP;
                const f = 2.8 / (2.8 - z2);
                const depth = (z2 + 1) / 2;
                const ox = x1 * ORB_R * kk * f;
                const oy = -y2 * ORB_R * kk * f;

                const g = clamp01((sweep * 1.4 - u) / 0.4);
                let a = 0.14 + 0.035 * Math.sin(DS[n] + time * 1.6) * (1 - g) + 0.32 * depth * depth + 0.75 * l * (1 - g) + g * (0.55 + 0.4 * depth) + 2 * g * (1 - g);
                a = Math.max(a, floor * (0.7 + 0.3 * depth));
                if (a > 1) a = 1;
                a *= eo;

                SX[n] = C0 + ox;
                SY[n] = C0 + oy;
                SD[n] = depth;
                SR[n] = (1.05 * (0.45 + 0.75 * depth) * f + 0.75 * l + g * 0.22) * (1 + rad) * (0.4 + 0.6 * eo);
                const ai = Math.round(a * A_STEPS);
                const gi = Math.round(g * G_STEPS);
                SC[n] = ai <= 0 ? -1 : gi * (A_STEPS + 1) + ai;
            }

            for (let pass = 0; pass < 2; pass++) {
                for (let n = 0; n < N; n++) {
                    const c = SC[n];
                    if (c < 0) continue;
                    if ((SD[n] >= 0.5) !== (pass === 1)) continue;
                    ctx.fillStyle = COLORS[c];
                    ctx.beginPath();
                    ctx.arc(SX[n], SY[n], SR[n], 0, TAU);
                    ctx.fill();
                }
            }
        }

        function frame(now) {
            if (!running) return;
            const dt = prefersReducedMotion ? 0 : Math.max(0, Math.min(0.05, (now - last) / 1000));
            last = now;
            draw(dt);
            raf = requestAnimationFrame(frame);
        }

        return {
            start() {
                lit.fill(0);
                pw[0] = 1; pw[1] = 0; pw[2] = 0; pw[3] = 0;
                prog = 0;
                rot = 0;
                time = prefersReducedMotion ? 1.2 : 0;
                resolving = false;
                startTs = performance.now();
                last = startTs;
                running = true;
                if (raf) cancelAnimationFrame(raf);
                raf = requestAnimationFrame(frame);
            },
            setProg(idx) {
                prog = idx % 4;
            },
            resolve() {
                resolving = true;
                resolveStartTs = performance.now();
            },
            stop() {
                running = false;
                resolving = false;
                if (raf) cancelAnimationFrame(raf);
                raf = 0;
                ctx.clearRect(0, 0, CANVAS_SIZE, CANVAS_SIZE);
            },
        };
    }

    const orb = createChatOrb(orbCanvas);

    function sleep(ms) {
        return new Promise(function (resolve) {
            setTimeout(resolve, Math.max(0, ms));
        });
    }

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

    function appendFormattedText(container, text, animateWords) {
        const lines = String(text || '').split('\n');
        const wordSpans = [];

        lines.forEach(function (line, lineIdx) {
            const parts = line.split(/(\*\*[^*]+\*\*)/g);
            parts.forEach(function (part) {
                const isBold = part.startsWith('**') && part.endsWith('**') && part.length > 4;
                const rawText = isBold ? part.slice(2, -2) : part;
                if (!rawText) return;

                if (!animateWords) {
                    if (isBold) {
                        const strong = document.createElement('strong');
                        strong.className = 'font-bold';
                        strong.textContent = rawText;
                        container.appendChild(strong);
                    } else {
                        container.appendChild(document.createTextNode(rawText));
                    }
                    return;
                }

                // Wrap words in .mo-w spans for smooth blur-fade word reveal
                const tokens = rawText.split(/(\s+)/);
                tokens.forEach(function (tok) {
                    if (!tok) return;
                    if (/^\s+$/.test(tok)) {
                        container.appendChild(document.createTextNode(tok));
                        return;
                    }
                    const span = document.createElement('span');
                    span.className = isBold ? 'mo-w font-bold' : 'mo-w';
                    span.textContent = tok;
                    container.appendChild(span);
                    wordSpans.push(span);
                });
            });
            if (lineIdx < lines.length - 1) {
                container.appendChild(document.createElement('br'));
            }
        });

        if (animateWords && wordSpans.length > 0) {
            const totalRevealMs = Math.min(520, wordSpans.length * 26);
            const stepMs = wordSpans.length > 1 ? totalRevealMs / (wordSpans.length - 1) : 0;
            wordSpans.forEach(function (span, idx) {
                setTimeout(function () {
                    span.classList.add('mo-w-visible');
                }, Math.round(idx * stepMs));
            });
        }
    }

    function appendMessageBubble(role, content, notice, animateWords) {
        if (emptyStateEl) {
            emptyStateEl.classList.add('hidden');
        }

        const wrapper = document.createElement('div');
        wrapper.className = role === 'user' ? 'flex justify-end' : 'flex flex-col items-start space-y-1';

        const bubble = document.createElement('div');
        if (role === 'user') {
            bubble.className = 'max-w-[85%] px-3.5 py-2.5 rounded-2xl rounded-br-xs bg-emerald-600 text-white text-xs leading-relaxed break-words shadow-2xs';
            bubble.textContent = content;
        } else {
            bubble.className = 'max-w-[90%] px-3.5 py-2.5 rounded-2xl rounded-bl-xs bg-[#162033] text-slate-100 text-xs leading-relaxed break-words border border-slate-800';
            appendFormattedText(bubble, content, Boolean(animateWords));
        }
        wrapper.appendChild(bubble);

        if (notice && role === 'assistant') {
            const note = document.createElement('span');
            note.className = 'text-[10px] text-slate-400 px-1';
            note.textContent = notice;
            wrapper.appendChild(note);
        }

        // Keep #chat-orb-stage at the bottom of #chat-messages
        if (orbStageEl && orbStageEl.parentNode === messagesEl) {
            messagesEl.insertBefore(wrapper, orbStageEl);
        } else {
            messagesEl.appendChild(wrapper);
        }
        scrollToBottom();
    }

    function renderHistory(history) {
        const children = Array.from(messagesEl.children);
        children.forEach(function (child) {
            if (child.id !== 'chat-empty-state' && child.id !== 'chat-orb-stage') {
                child.remove();
            }
        });

        if (!history || history.length === 0) {
            if (emptyStateEl) emptyStateEl.classList.remove('hidden');
            return;
        }

        history.forEach(function (item) {
            appendMessageBubble(item.role, item.content, item.notice, false);
        });
    }

    function setOrbLabel(text, isDone) {
        if (!orbLabelEl || !orbLabelTextEl) return;
        orbLabelEl.classList.remove('mo-in', 'mo-done');
        void orbLabelEl.offsetWidth;
        orbLabelTextEl.textContent = text;
        orbLabelEl.classList.add('mo-in');
        if (isDone) {
            orbLabelEl.classList.add('mo-done');
            if (orbDotsEl) orbDotsEl.classList.add('hidden');
        } else {
            if (orbDotsEl) orbDotsEl.classList.remove('hidden');
        }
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
        if (isSubmitting) return;
        if (!trimmed) {
            chatForm.classList.remove('mo-form-shake');
            void chatForm.offsetWidth;
            chatForm.classList.add('mo-form-shake');
            showError('Please enter a question before sending.');
            return;
        }

        const wordCount = trimmed.split(/\s+/).filter(Boolean).length;
        const isQuickMode = wordCount < 2;
        const thinkDelayMs = isQuickMode ? QUICK_THINK_MS : MIN_THINK_MS;

        hideError();
        isSubmitting = true;
        sendBtn.disabled = true;
        appendMessageBubble('user', trimmed, null, false);
        chatInput.value = '';

        let labelIndex = 0;
        let labelTimer = null;
        let quickShowTimer = null;

        function startOrbStage() {
            if (!orbStageEl) return;
            if (orbPulseEl) orbPulseEl.classList.remove('is-pulsing');
            setOrbLabel(THINK_LABELS[0], false);
            orbStageEl.classList.remove('hidden');
            orb.start();
            scrollToBottom();
            labelTimer = setInterval(function () {
                labelIndex = (labelIndex + 1) % THINK_LABELS.length;
                orb.setProg(labelIndex);
                setOrbLabel(THINK_LABELS[labelIndex], false);
            }, 720);
        }

        if (isQuickMode) {
            // Only show orb if backend takes longer than 200ms; otherwise reply immediately
            quickShowTimer = setTimeout(startOrbStage, 200);
        } else {
            startOrbStage();
        }

        try {
            const fetchPromise = fetch('/api/chat/', {
                method: 'POST',
                credentials: 'same-origin',
                headers: {
                    'Content-Type': 'application/json',
                    'Accept': 'application/json',
                    'X-CSRFToken': getCsrfToken(),
                },
                body: JSON.stringify({ message: trimmed }),
            }).then(async function (resp) {
                const data = await resp.json().catch(function () { return {}; });
                return { ok: resp.ok, data: data };
            });

            // Wait for API response (+ minimum 5s thinking animation when wordCount >= 2)
            const results = thinkDelayMs > 0
                ? await Promise.all([fetchPromise, sleep(thinkDelayMs)])
                : [await fetchPromise];
            const outcome = results[0];

            if (quickShowTimer) {
                clearTimeout(quickShowTimer);
                quickShowTimer = null;
            }
            if (labelTimer) {
                clearInterval(labelTimer);
                labelTimer = null;
            }

            if (!outcome.ok) {
                if (orbStageEl) orbStageEl.classList.add('hidden');
                orb.stop();
                showError(outcome.data.error || 'Could not process your question right now. Please try again.');
            } else {
                if (!isQuickMode && orbStageEl) {
                    // Emerald resolve sweep + "Done" pulse before unfolding the answer
                    orb.resolve();
                    setOrbLabel('Done', true);
                    if (orbPulseEl) {
                        orbPulseEl.classList.remove('is-pulsing');
                        void orbPulseEl.offsetWidth;
                        orbPulseEl.classList.add('is-pulsing');
                    }
                    await sleep(prefersReducedMotion ? 180 : 480);
                }
                if (orbStageEl) orbStageEl.classList.add('hidden');
                orb.stop();
                appendMessageBubble('assistant', outcome.data.reply, outcome.data.notice, !isQuickMode);
            }
        } catch (err) {
            if (quickShowTimer) clearTimeout(quickShowTimer);
            if (labelTimer) clearInterval(labelTimer);
            if (orbStageEl) orbStageEl.classList.add('hidden');
            orb.stop();
            showError('Network error while contacting the assistant. Please check your connection.');
        } finally {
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
