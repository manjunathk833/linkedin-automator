let currentJobs = [];
let currentJobIndex = 0;
let approvedJobs = [];
let approvedCount = 0;
let trackedApplications = [];
let activeTab = 'pending';
let selectedResumeVersion = 'tailored'; // 'tailored' or 'standard'
let currentModalTab = 'tailored';

// --- Tab Switching ---
function switchTab(tab) {
    activeTab = tab;
    const tabPending = document.getElementById('tab-pending');
    const tabApproved = document.getElementById('tab-approved');
    const tabTracking = document.getElementById('tab-tracking');
    const tabPosts = document.getElementById('tab-posts');
    const secPending = document.getElementById('pending-section');
    const secApproved = document.getElementById('approved-section');
    const secTracking = document.getElementById('tracking-section');
    const secPosts = document.getElementById('posts-section');

    [tabPending, tabApproved, tabTracking, tabPosts].forEach(t => t && t.classList.remove('active'));
    [secPending, secApproved, secTracking, secPosts].forEach(s => s && s.classList.add('hidden'));

    if (tab === 'pending') {
        if (tabPending) tabPending.classList.add('active');
        if (secPending) secPending.classList.remove('hidden');
        if (currentJobs.length > 0 && currentJobIndex < currentJobs.length) {
            renderJob(currentJobIndex);
        }
    } else if (tab === 'approved') {
        if (tabApproved) tabApproved.classList.add('active');
        if (secApproved) secApproved.classList.remove('hidden');
        fetchApprovedJobs();
    } else if (tab === 'tracking') {
        if (tabTracking) tabTracking.classList.add('active');
        if (secTracking) secTracking.classList.remove('hidden');
        loadAppliedTracking();
    } else if (tab === 'posts') {
        if (tabPosts) tabPosts.classList.add('active');
        if (secPosts) secPosts.classList.remove('hidden');
        loadHiringPosts();
    }
}

// --- Status Badges & Toasts ---
async function updateQueueBadges() {
    const queueCountEl = document.getElementById('queue-count');
    const approvedCountEl = document.getElementById('approved-count');
    const emptyApprovedCountEl = document.getElementById('empty-approved-count');
    const trackingCountEl = document.getElementById('tracking-count');
    const postsCountEl = document.getElementById('posts-count');

    if (queueCountEl) queueCountEl.innerText = currentJobs.length;
    if (approvedCountEl) approvedCountEl.innerText = approvedCount;
    if (emptyApprovedCountEl) emptyApprovedCountEl.innerText = approvedCount;

    if (trackingCountEl) {
        try {
            const resp = await fetch('/api/tracking/applied?limit=1');
            if (resp.ok) {
                const data = await resp.json();
                const total = data.stats?.total_applied ?? (data.total || 0);
                trackingCountEl.innerText = total;
            }
        } catch (e) {
            // Silently ignore badge network failure
        }
    }

    if (postsCountEl) {
        try {
            const resp = await fetch('/api/posts?limit=1');
            if (resp.ok) {
                const data = await resp.json();
                const total = data.stats?.new_leads ?? (data.count || 0);
                postsCountEl.innerText = total;
            }
        } catch (e) {
            // Silently ignore badge network failure
        }
    }
}

function showToast(message, type = 'success') {
    const container = document.getElementById('toast-container');
    if (!container) return;
    const toast = document.createElement('div');
    toast.className = `toast ${type === 'reject' ? 'toast-reject' : ''}`;
    toast.innerHTML = type === 'reject'
        ? `<span>✕</span> <span>${message}</span>`
        : `<span>✓</span> <span>${message}</span>`;
    container.appendChild(toast);
    setTimeout(() => {
        toast.style.opacity = '0';
        toast.style.transform = 'translateY(10px)';
        setTimeout(() => toast.remove(), 300);
    }, 2800);
}

// --- Initialization ---
document.addEventListener('DOMContentLoaded', () => {
    fetchSniperConfig();
    fetchSystemHealth();
    fetchJobs();

    document.getElementById('btn-approve').addEventListener('click', approveJob);
    document.getElementById('btn-reject').addEventListener('click', rejectJob);
});

// --- Source Badge Formatting Helper ---
function formatSourceBadge(source, appType) {
    const s = String(source || '').toLowerCase();
    const a = String(appType || '').toUpperCase();

    if (s.includes('linkedin') || a.includes('EASY_APPLY') || a.includes('LINKEDIN')) {
        if (a === 'LINKEDIN_EXTERNAL' || a.includes('EXTERNAL')) {
            return {
                label: '🌐 LinkedIn External',
                cssClass: 'badge-linkedin-ext',
                icon: '🌐'
            };
        }
        return {
            label: '⚡ LinkedIn Easy Apply',
            cssClass: 'badge-linkedin-easy',
            icon: '⚡'
        };
    }
    if (s.includes('greenhouse') || a.includes('GREENHOUSE')) {
        return {
            label: '🟢 Greenhouse ATS',
            cssClass: 'badge-greenhouse',
            icon: '🟢'
        };
    }
    if (s.includes('lever') || a.includes('LEVER')) {
        return {
            label: '🐬 Lever ATS',
            cssClass: 'badge-lever',
            icon: '🐬'
        };
    }
    if (s.includes('ashby') || a.includes('ASHBY')) {
        return {
            label: '🟣 Ashby ATS',
            cssClass: 'badge-ashby',
            icon: '🟣'
        };
    }
    if (s.includes('workday') || a.includes('WORKDAY')) {
        return {
            label: '🟠 Workday ATS',
            cssClass: 'badge-workday',
            icon: '🟠'
        };
    }
    if (s.includes('hirist') || a.includes('HIRIST')) {
        return {
            label: '🔴 Hirist Tech',
            cssClass: 'badge-hirist',
            icon: '🔴'
        };
    }
    if (s.includes('instahyre') || a.includes('INSTAHYRE')) {
        return {
            label: '🔷 Instahyre',
            cssClass: 'badge-instahyre',
            icon: '🔷'
        };
    }
    if (s.includes('amazon') || a.includes('AMAZON')) {
        return {
            label: '🟠 Amazon Jobs',
            cssClass: 'badge-workday',
            icon: '🟠'
        };
    }
    if (s.includes('eightfold') || a.includes('EIGHTFOLD')) {
        return {
            label: '🟦 Eightfold AI',
            cssClass: 'badge-lever',
            icon: '🟦'
        };
    }
    if (s.includes('apple') || a.includes('APPLE')) {
        return {
            label: '🍎 Apple Jobs',
            cssClass: 'badge-generic-ats',
            icon: '🍎'
        };
    }
    if (s.includes('google') || a.includes('GOOGLE')) {
        return {
            label: '🔵 Google Careers',
            cssClass: 'badge-lever',
            icon: '🔵'
        };
    }
    if (s.includes('comeet') || a.includes('COMEET')) {
        return {
            label: '💠 Comeet ATS',
            cssClass: 'badge-ashby',
            icon: '💠'
        };
    }
    if (s.includes('mercor') || a.includes('MERCOR')) {
        return {
            label: '🌍 Mercor (USD/hr)',
            cssClass: 'badge-greenhouse',
            icon: '🌍'
        };
    }
    if (s.includes('alignerr') || a.includes('ALIGNERR')) {
        return {
            label: '🌍 Alignerr (USD/hr)',
            cssClass: 'badge-greenhouse',
            icon: '🌍'
        };
    }
    if (
        s.includes('jobicy') || s.includes('arbeitnow') || s.includes('remoteok') ||
        s.includes('himalayas') || s.includes('wwr') || s.includes('workingnomads') ||
        s.includes('remotive') || a.startsWith('GLOBAL_')
    ) {
        const cleanName = (source || 'Global Remote').toUpperCase();
        return {
            label: `🌍 ${cleanName} Remote`,
            cssClass: 'badge-greenhouse',
            icon: '🌍'
        };
    }
    const fallbackText = (source || 'ATS').toUpperCase();
    return {
        label: `💼 ${fallbackText} ATS`,
        cssClass: 'badge-generic-ats',
        icon: '💼'
    };
}

// --- Tab 1: Pending Jobs Logic ---
async function fetchJobs() {
    try {
        const response = await fetch('/api/pending-jobs');
        const data = await response.json();
        currentJobs = data.jobs || [];
        approvedCount = data.approved_count || 0;
        currentJobIndex = 0;
        
        updateQueueBadges();
        document.getElementById('loading').classList.add('hidden');
        
        if (currentJobs.length > 0) {
            renderJob(0);
        } else {
            document.getElementById('job-view').classList.add('hidden');
            document.getElementById('empty-state').classList.remove('hidden');
            // If pending is empty but approved has jobs, automatically show the approved tab!
            if (approvedCount > 0) {
                switchTab('approved');
            }
        }
    } catch (error) {
        console.error('Error fetching pending jobs:', error);
    }
}

function renderJob(index) {
    const job = currentJobs[index];
    if (!job) return;
    
    document.getElementById('job-view').classList.remove('hidden');
    document.getElementById('empty-state').classList.add('hidden');
    
    // Left Col — Job Details
    const jd = job.job_details || {};
    document.getElementById('job-title').innerText = jd.title || 'Untitled';
    document.getElementById('job-company').innerText = jd.company || 'Unknown';

    // Source platform badge
    const badgeInfo = formatSourceBadge(job.source_platform || job.source, job.application_type);
    const sourceEl = document.getElementById('job-source-badge');
    if (sourceEl) {
        sourceEl.innerText = badgeInfo.label;
        sourceEl.className = `section-badge ${badgeInfo.cssClass}`;
    }

    // Company Tier badge
    const tierEl = document.getElementById('job-tier-badge');
    if (tierEl) {
        const tierBadge = formatCompanyTierBadge(job.company_tier);
        if (tierBadge) {
            tierEl.innerText = tierBadge.label;
            tierEl.className = `tier-pill ${tierBadge.cssClass}`;
        } else {
            tierEl.className = 'tier-pill hidden';
        }
    }

    // Referral SLA badge (48h Elite / 72h Fortress countdown or auto-release)
    const slaEl = document.getElementById('job-sla-badge');
    if (slaEl) {
        const slaBadge = formatReferralSlaBadge(job.referral_sla);
        if (slaBadge) {
            slaEl.innerText = slaBadge.label;
            slaEl.className = `sla-pill ${slaBadge.cssClass}`;
            slaEl.title = slaBadge.title || '';
        } else {
            slaEl.className = 'sla-pill hidden';
        }
    }

    // Dream Org / Fortress Top-30 FY-Unlock priority badge
    const dreamBadge = document.getElementById('job-dream-badge');
    if (dreamBadge) {
        if (job.is_fortress_org && job.fortress_badge) {
            dreamBadge.innerText = job.fortress_rank && job.fortress_rank <= 30
                ? `${job.fortress_badge} (#${job.fortress_rank})`
                : job.fortress_badge;
            dreamBadge.classList.remove('hidden');
        } else if (job.is_dream_org) {
            dreamBadge.innerText = '⭐ DREAM ORG';
            dreamBadge.classList.remove('hidden');
        } else {
            dreamBadge.classList.add('hidden');
        }
    }

    // Staging Referral Button for Dream Orgs
    const referralStagingBtn = document.getElementById('btn-referral-staging');
    if (referralStagingBtn) {
        if (job.is_dream_org) {
            referralStagingBtn.classList.remove('hidden');
        } else {
            referralStagingBtn.classList.add('hidden');
        }
    }

    // Dynamic Location Pill with US / Non-India Warning
    const locInfo = job.location_info || {
        location_text: jd.location || 'Not specified',
        is_us_only: false,
        is_india: false,
        badge_type: 'neutral',
        badge_label: `📍 ${jd.location || 'Not specified'}`
    };
    const locPill = document.getElementById('job-location-pill');
    if (locPill) {
        locPill.className = `location-pill ${locInfo.badge_type || 'neutral'}`;
        locPill.innerText = locInfo.badge_label || `📍 ${locInfo.location_text}`;
    }

    // Meta Matrix Values
    const locVal = document.getElementById('job-location');
    if (locVal) locVal.innerText = locInfo.location_text || jd.location || 'Not specified';

    const expVal = document.getElementById('job-experience');
    if (expVal) expVal.innerText = job.experience_required || 'Not specified';

    const salVal = document.getElementById('job-salary');
    if (salVal) salVal.innerText = job.salary_estimate || jd.salary_range || 'Competitive';

    // Direct Job URL Link Button
    const linkBtn = document.getElementById('job-link-btn');
    const jobUrl = job.direct_link || job.url || job.job_url || '#';
    if (linkBtn) {
        if (jobUrl && jobUrl !== '#') {
            linkBtn.href = jobUrl;
            linkBtn.style.display = 'inline-flex';
            linkBtn.innerText = 'View Live Job ↗';
        } else {
            linkBtn.style.display = 'none';
        }
    }

    // Matched Keywords Tags
    const tagsContainer = document.getElementById('job-matched-tags');
    if (tagsContainer) {
        tagsContainer.innerHTML = '';
        const keywords = job.matched_keywords || [];
        if (keywords.length > 0) {
            keywords.forEach(kw => {
                const span = document.createElement('span');
                span.className = 'keyword-tag';
                span.innerText = kw;
                tagsContainer.appendChild(span);
            });
        } else {
            tagsContainer.innerHTML = '<span class="muted" style="font-size: 0.8rem; font-style: italic;">General QA/SDET match</span>';
        }
    }

    document.getElementById('job-reqs').innerText = jd.requirements || jd.description || 'No requirements provided';
    
    // Reset or preserve resume version for current job
    selectedResumeVersion = job._selected_version || 'tailored';
    updateResumeView();
}

function switchResumeVersion(version) {
    selectedResumeVersion = version;
    const job = currentJobs[currentJobIndex];
    if (job) {
        job._selected_version = version;
    }
    updateResumeView();
}

function updateResumeView() {
    const job = currentJobs[currentJobIndex];
    if (!job) return;

    const toggleTailored = document.getElementById('toggle-tailored');
    const toggleStandard = document.getElementById('toggle-standard');
    const sectionTitle = document.getElementById('achievements-section-title');
    const versionTag = document.getElementById('resume-version-tag');
    const approveBtn = document.getElementById('btn-approve');

    if (selectedResumeVersion === 'standard') {
        if (toggleStandard) toggleStandard.classList.add('active');
        if (toggleTailored) toggleTailored.classList.remove('active');
        if (sectionTitle) sectionTitle.innerText = '📄 Standard Base Achievements';
        if (versionTag) {
            versionTag.innerText = 'Standard Base';
            versionTag.className = 'version-tag standard';
        }
        if (approveBtn) approveBtn.innerText = 'Approve with Standard Base Resume';
    } else {
        if (toggleTailored) toggleTailored.classList.add('active');
        if (toggleStandard) toggleStandard.classList.remove('active');
        if (sectionTitle) sectionTitle.innerText = '✨ Tailored Achievements';
        if (versionTag) {
            versionTag.innerText = 'Tailored';
            versionTag.className = 'version-tag tailored';
        }
        if (approveBtn) approveBtn.innerText = 'Approve with Tailored Resume';
    }

    // Determine which resume data source to render
    const activeResume = (selectedResumeVersion === 'standard')
        ? (job.standard_resume || {})
        : (job.tailored_resume || {});
    
    const pd = activeResume.personal_details || (job.tailored_resume || {}).personal_details || {};
    const candNameEl = document.getElementById('cand-name');
    const candEmailEl = document.getElementById('cand-email');
    if (candNameEl) candNameEl.innerText = pd.full_name || 'Candidate Name';
    if (candEmailEl) candEmailEl.innerText = pd.email || '';

    const expList = document.getElementById('experience-list');
    if (!expList) return;
    expList.innerHTML = '';

    const expHistory = activeResume.experience_history || [];
    if (expHistory.length === 0) {
        expList.innerHTML = `<p style="color: #94a3b8; font-style: italic;">No ${selectedResumeVersion} achievements available.</p>`;
    } else {
        expHistory.forEach(exp => {
            const div = document.createElement('div');
            div.style.marginBottom = '1rem';
            div.innerHTML = `<strong style="color: #60a5fa; font-size: 0.95rem;">${exp.role || ''} @ ${exp.company || ''}</strong><br>`;
            
            if (selectedResumeVersion === 'tailored') {
                const bullets = exp.achievements_diff || (exp.achievements || []).map(a => ({ text: a, is_tailored: false }));
                bullets.forEach(item => {
                    const achText = typeof item === 'string' ? item : item.text;
                    const isTailored = typeof item === 'object' && item.is_tailored;
                    if (isTailored) {
                        div.innerHTML += `<div class="diff-bullet is-tailored"><span class="diff-tag">✨ Tailored</span> ${achText}</div>`;
                    } else {
                        div.innerHTML += `<div class="diff-bullet">• ${achText}</div>`;
                    }
                });
            } else {
                (exp.achievements || []).forEach(ach => {
                    div.innerHTML += `<div class="diff-bullet">• ${ach}</div>`;
                });
            }
            
            div.innerHTML += `<div style="margin-top: 6px;">`;
            (exp.tech_tags || []).forEach(tag => {
                div.innerHTML += `<span class="keyword-tag" style="margin-right: 4px;">${tag}</span>`;
            });
            div.innerHTML += `</div>`;
            expList.appendChild(div);
        });
    }
}

async function approveJob() {
    const job = currentJobs[currentJobIndex];
    if (!job) return;

    const approveBtn = document.getElementById('btn-approve');
    const origText = approveBtn.innerText;
    approveBtn.innerText = 'Approving & Compiling PDF...';
    approveBtn.disabled = true;
    
    // Inject chosen resume version into payload
    const approvalPayload = Object.assign({}, job, {
        resume_choice: selectedResumeVersion || 'tailored'
    });
    
    try {
        const response = await fetch(`/api/approve/${job.job_id}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(approvalPayload)
        });
        
        if (response.ok) {
            const companyName = job.job_details?.company || 'Company';
            approvedCount++;
            const chosenVer = selectedResumeVersion === 'standard' ? 'Standard Base' : 'Tailored';
            showToast(`Approved with ${chosenVer} PDF for ${companyName}`);
            removeCurrentJobAndAdvance();
        } else {
            const errData = await response.json().catch(() => ({ detail: response.statusText }));
            let message = errData.detail || 'Unknown error occurred.';
            if (typeof message === 'string' && message.includes('validation error')) {
                message = message.replace(/\n\s*For further information visit.*/g, '');
            }
            alert(`Approval Notice:\n\n${message}\n\nPlease check the highlighted fields.`);
        }
    } catch (error) {
        alert(`Network error during approval: ${error.message}`);
    } finally {
        approveBtn.innerText = origText;
        approveBtn.disabled = false;
    }
}

// --- PDF Preview & Comparison Modal Logic ---
function openPdfModal() {
    const job = currentJobs[currentJobIndex];
    if (!job) return;

    const modal = document.getElementById('pdf-modal');
    if (!modal) return;

    const jd = job.job_details || {};
    const headingEl = document.getElementById('modal-heading');
    if (headingEl) {
        headingEl.innerText = `${jd.title || 'Job'} @ ${jd.company || 'Company'}`;
    }

    currentModalTab = selectedResumeVersion || 'tailored';
    modal.classList.remove('hidden');
    switchModalPdfTab(currentModalTab);
}

function closePdfModal() {
    const modal = document.getElementById('pdf-modal');
    const iframe = document.getElementById('pdf-frame');
    if (modal) modal.classList.add('hidden');
    if (iframe) iframe.src = 'about:blank';
}

function handleModalOverlayClick(event) {
    if (event.target && event.target.id === 'pdf-modal') {
        closePdfModal();
    }
}

function switchModalPdfTab(version) {
    currentModalTab = version;
    const tabTailored = document.getElementById('modal-tab-tailored');
    const tabStandard = document.getElementById('modal-tab-standard');
    const iframe = document.getElementById('pdf-frame');
    const selectionLabel = document.getElementById('modal-selection-label');
    const chooseBtn = document.getElementById('btn-modal-choose-version');
    const spinner = document.getElementById('pdf-spinner');
    const extLink = document.getElementById('modal-tab-open-external');

    let pdfUrl = '/api/pdf/standard';
    if (version === 'standard') {
        if (tabStandard) tabStandard.classList.add('active');
        if (tabTailored) tabTailored.classList.remove('active');
        if (selectionLabel) selectionLabel.innerText = '📄 Standard Base Resume';
        if (chooseBtn) chooseBtn.innerText = '✓ Select Standard Base Version';
        pdfUrl = '/api/pdf/standard';
    } else {
        if (tabTailored) tabTailored.classList.add('active');
        if (tabStandard) tabStandard.classList.remove('active');
        if (selectionLabel) selectionLabel.innerText = '✨ Tailored Resume';
        if (chooseBtn) chooseBtn.innerText = '✓ Select Tailored Version';
        const job = currentJobs[currentJobIndex];
        pdfUrl = job ? `/api/pdf/preview/${job.job_id}?version=tailored` : '/api/pdf/standard';
    }

    if (extLink) extLink.href = pdfUrl;

    if (iframe) {
        if (spinner) spinner.classList.remove('hidden');
        iframe.onload = () => {
            if (spinner) spinner.classList.add('hidden');
        };
        // Fallback auto-dismiss in case Chrome's PDF viewer suppresses DOM onload event
        setTimeout(() => {
            if (spinner) spinner.classList.add('hidden');
        }, 1000);

        iframe.src = pdfUrl;
    }
}

function confirmVersionAndClose() {
    switchResumeVersion(currentModalTab);
    closePdfModal();
    const verName = currentModalTab === 'standard' ? 'Standard Base' : 'Tailored';
    showToast(`Active selection updated to ${verName} Resume`);
}

async function rejectJob() {
    const job = currentJobs[currentJobIndex];
    if (!job) return;
    try {
        const response = await fetch(`/api/reject/${job.job_id}`, { method: 'POST' });
        if (response.ok) {
            const companyName = job.job_details?.company || 'Job';
            showToast(`Skipped ${companyName}`, 'reject');
            removeCurrentJobAndAdvance();
        }
    } catch (error) {
        console.error('Rejection failed:', error);
    }
}

function removeCurrentJobAndAdvance() {
    if (currentJobs.length === 0) return;
    currentJobs.splice(currentJobIndex, 1);
    updateQueueBadges();
    
    if (currentJobs.length === 0) {
        document.getElementById('job-view').classList.add('hidden');
        document.getElementById('empty-state').classList.remove('hidden');
    } else {
        if (currentJobIndex >= currentJobs.length) {
            currentJobIndex = 0;
        }
        renderJob(currentJobIndex);
    }
}

// --- TAB 2: Ready to Apply Command Center ---
async function fetchApprovedJobs() {
    const listContainer = document.getElementById('approved-jobs-list');
    const loadingEl = document.getElementById('approved-loading');
    const emptyEl = document.getElementById('approved-empty-state');

    loadingEl.classList.remove('hidden');
    listContainer.innerHTML = '';
    emptyEl.classList.add('hidden');

    try {
        const response = await fetch('/api/approved-jobs');
        const data = await response.json();
        approvedJobs = data.jobs || [];
        approvedCount = data.total_approved || approvedJobs.length;

        // Update budget banner
        const budget = data.budget || {};
        document.getElementById('budget-used').innerText = budget.current_count || budget.used_today || 0;
        document.getElementById('budget-max').innerText = budget.daily_limit || 200;

        updateQueueBadges();
        loadingEl.classList.add('hidden');

        if (approvedJobs.length === 0) {
            emptyEl.classList.remove('hidden');
        } else {
            renderApprovedGrid(approvedJobs);
        }
    } catch (error) {
        console.error('Error fetching approved jobs:', error);
        loadingEl.classList.add('hidden');
    }
}

function renderApprovedGrid(jobs) {
    const listContainer = document.getElementById('approved-jobs-list');
    const emptyEl = document.getElementById('approved-empty-state');
    listContainer.innerHTML = '';

    if (!jobs || jobs.length === 0) {
        emptyEl.classList.remove('hidden');
        return;
    }
    emptyEl.classList.add('hidden');

    jobs.forEach(job => {
        const card = document.createElement('div');
        card.className = 'approved-card';
        card.id = `approved-card-${job.job_id}`;

        const badgeInfo = formatSourceBadge(job.source, job.application_type);
        const tierBadge = formatCompanyTierBadge(job.company_tier);
        const tierHtml = tierBadge ? `<span class="tier-pill ${tierBadge.cssClass}">${escapeAttrHtml(tierBadge.label)}</span>` : '';
        const slaBadge = formatReferralSlaBadge(job.referral_sla);
        const slaHtml = slaBadge
            ? `<span class="sla-pill ${slaBadge.cssClass}" title="${escapeAttrHtml(slaBadge.title || '')}">${escapeAttrHtml(slaBadge.label)}</span>`
            : '';
        const dreamHtml = job.is_dream_org ? '<span class="dream-pill">⭐ Dream Org</span>' : '';

        const keywordsHtml = (job.matched_keywords || []).slice(0, 4)
            .map(k => `<span class="keyword-tag">${escapeAttrHtml(k)}</span>`).join('');

        const referralBtnHtml = job.is_dream_org
            ? `<button class="btn-referral" onclick="openReferralModal('${escapeAttrHtml(job.job_id)}')" title="Generate targeted LinkedIn referral note for Engineering Manager">🤝 Referral Note</button>`
            : '';

        card.innerHTML = `
            <div>
                <div class="card-top">
                    <div class="company-title">
                        <h3>${escapeAttrHtml(job.company)}</h3>
                        <p>${escapeAttrHtml(job.title)}</p>
                    </div>
                    <div class="badge-cluster">
                        ${tierHtml}
                        ${slaHtml}
                        ${dreamHtml}
                        <span class="source-pill ${badgeInfo.cssClass}">${escapeAttrHtml(badgeInfo.label)}</span>
                    </div>
                </div>
                <div class="card-meta">
                    <span>📍 ${escapeAttrHtml(job.location || 'Remote')}</span>
                    <span>📑 ATS PDF Ready</span>
                </div>
                <div class="tags-row">
                    ${keywordsHtml}
                </div>
            </div>
            <div class="card-footer">
                <div class="footer-left">
                    <a href="/api/pdf/${job.job_id}" target="_blank" class="btn-pdf">
                        📄 View PDF
                    </a>
                    ${referralBtnHtml}
                    <button class="btn-copilot" onclick="autofillApprovedJob('${job.job_id}', this)">
                        🚀 Launch Copilot
                    </button>
                    <button class="btn-manual" onclick="manualApplyApprovedJob('${job.job_id}', this)" title="Open in Chrome with Candidate Cheat Sheet">
                        🖐️ Manual Apply
                    </button>
                    <button class="btn-mark-applied" onclick="markApprovedJobApplied('${job.job_id}', this)" title="Mark as applied and move to tracking">
                        ✅ Applied
                    </button>
                </div>
                <button class="btn-discard" title="Discard from approved" onclick="discardApprovedJob('${job.job_id}', this)">
                    ✕
                </button>
            </div>
        `;
        listContainer.appendChild(card);
    });
}

function filterApprovedJobs() {
    const query = document.getElementById('approved-search').value.toLowerCase().trim();
    if (!query) {
        renderApprovedGrid(approvedJobs);
        return;
    }
    const filtered = approvedJobs.filter(job => {
        const companyMatch = (job.company || '').toLowerCase().includes(query);
        const titleMatch = (job.title || '').toLowerCase().includes(query);
        const kwMatch = (job.matched_keywords || []).some(k => k.toLowerCase().includes(query));
        const badgeInfo = formatSourceBadge(job.source, job.application_type);
        const sourceMatch = (job.source || '').toLowerCase().includes(query) || badgeInfo.label.toLowerCase().includes(query);
        return companyMatch || titleMatch || kwMatch || sourceMatch;
    });
    renderApprovedGrid(filtered);
}

async function autofillApprovedJob(jobId, btnElement) {
    const job = approvedJobs.find(j => j.job_id === jobId);
    if (job && job.is_dream_org) {
        showDreamAdvisoryModal(jobId, () => executeAutofillApprovedJob(jobId, btnElement));
        return;
    }
    await executeAutofillApprovedJob(jobId, btnElement);
}

async function executeAutofillApprovedJob(jobId, btnElement) {
    const origText = btnElement.innerText;
    btnElement.innerText = '⏳ Launching...';
    btnElement.disabled = true;

    try {
        const response = await fetch(`/api/autofill/${jobId}`, { method: 'POST' });
        const res = await response.json();
        
        if (response.ok) {
            showToast(`Stealth Browser launched! Form pre-filled & paused for your review.`);
            // Update budget
            const usedEl = document.getElementById('budget-used');
            if (usedEl) {
                const currentUsed = parseInt(usedEl.innerText, 10) || 0;
                usedEl.innerText = currentUsed + 1;
            }
        } else {
            alert(`Autofill Notice:\n\n${res.detail || response.statusText}`);
        }
    } catch (e) {
        console.error('Autofill error:', e);
        alert('Autofill network error: ' + e.message);
    } finally {
        btnElement.innerText = origText;
        btnElement.disabled = false;
    }
}

async function manualApplyApprovedJob(jobId, btnElement) {
    const origText = btnElement.innerText;
    btnElement.innerText = '⏳ Opening...';
    btnElement.disabled = true;

    try {
        const response = await fetch(`/api/autofill/manual/${jobId}`, { method: 'POST' });
        const res = await response.json();
        
        if (response.ok) {
            showToast(`Headful Chrome launched with Candidate Cheat Sheet!`);
            const usedEl = document.getElementById('budget-used');
            if (usedEl) {
                const currentUsed = parseInt(usedEl.innerText, 10) || 0;
                usedEl.innerText = currentUsed + 1;
            }
        } else {
            alert(`Manual Apply Notice:\n\n${res.detail || response.statusText}`);
        }
    } catch (e) {
        console.error('Manual apply error:', e);
        alert('Manual apply network error: ' + e.message);
    } finally {
        btnElement.innerText = origText;
        btnElement.disabled = false;
    }
}

async function manualApplyCurrentStagingJob() {
    const job = currentJobs[currentJobIndex];
    if (!job) return;
    const btn = document.getElementById('btn-manual-staging');
    if (btn) {
        btn.innerText = '⏳ Opening...';
        btn.disabled = true;
    }
    try {
        const response = await fetch(`/api/autofill/manual/${job.job_id}`, { method: 'POST' });
        const res = await response.json();
        if (response.ok) {
            showToast(`Headful Chrome launched with Candidate Cheat Sheet!`);
            const usedEl = document.getElementById('budget-used');
            if (usedEl) {
                const currentUsed = parseInt(usedEl.innerText, 10) || 0;
                usedEl.innerText = currentUsed + 1;
            }
        } else {
            alert(`Manual Apply Notice:\n\n${res.detail || response.statusText}`);
        }
    } catch (e) {
        console.error('Manual apply error:', e);
        alert('Manual apply network error: ' + e.message);
    } finally {
        if (btn) {
            btn.innerText = '🖐️ Manual Apply';
            btn.disabled = false;
        }
    }
}

async function discardApprovedJob(jobId, btnElement) {
    if (!confirm('Remove this application from your approved queue?')) return;

    try {
        const response = await fetch(`/api/approved/${jobId}`, { method: 'DELETE' });
        if (response.ok) {
            approvedJobs = approvedJobs.filter(j => j.job_id !== jobId);
            approvedCount = approvedJobs.length;
            updateQueueBadges();
            
            const card = document.getElementById(`approved-card-${jobId}`);
            if (card) {
                card.style.opacity = '0';
                card.style.transform = 'scale(0.95)';
                setTimeout(() => card.remove(), 250);
            }
            showToast('Job removed from approved queue', 'reject');
        } else {
            alert('Failed to remove job.');
        }
    } catch (e) {
        console.error('Error discarding job:', e);
    }
}

async function batchApplyNext() {
    if (approvedJobs.length === 0) {
        alert('No approved jobs available to apply.');
        return;
    }

    const nextJob = approvedJobs[0];
    const card = document.getElementById(`approved-card-${nextJob.job_id}`);
    const btn = card ? card.querySelector('.btn-copilot') : null;

    if (confirm(`Launch assisted copilot for next job: ${nextJob.title} @ ${nextJob.company}?`)) {
        if (btn) {
            autofillApprovedJob(nextJob.job_id, btn);
        } else {
            const fakeBtn = document.createElement('button');
            autofillApprovedJob(nextJob.job_id, fakeBtn);
        }
    }
}

// --- TAB 3: APPLIED TRACKING DASHBOARD LOGIC ---

async function markCurrentJobApplied() {
    const job = currentJobs[currentJobIndex];
    if (!job) return;

    const companyName = job.job_details?.company || 'Company';
    const jobTitle = job.job_details?.title || 'this role';
    const confirmed = confirm(`Confirm Submission:\n\nHave you submitted your application for ${jobTitle} @ ${companyName}?\n\nClick OK to record as applied and move to tracking.`);
    if (!confirmed) return;

    const btn = document.getElementById('btn-mark-applied-staging');
    const origText = btn ? btn.innerText : '';
    if (btn) {
        btn.innerText = '⏳ Saving...';
        btn.disabled = true;
    }

    try {
        let response = await fetch(`/api/tracking/mark-applied/${job.job_id}`, {
            method: 'POST'
        });
        let data = await response.json();

        // If automated submission verification was not met (HTTP 412), offer manual override
        if (response.status === 412) {
            const errorMsg = (typeof data.detail === 'object' && data.detail !== null)
                ? (data.detail.message || data.detail.error || 'No automated submission confirmation log found.')
                : (data.detail || 'Application confirmation screen not verified.');
            const forceConfirm = confirm(`${errorMsg}\n\nDid you submit this application manually (e.g. via referral or company website)?\n\nClick OK to record as applied anyway (manual override).`);
            if (forceConfirm) {
                response = await fetch(`/api/tracking/mark-applied/${job.job_id}?force=true`, {
                    method: 'POST'
                });
                data = await response.json();
            }
        }

        if (response.ok) {
            showToast(`✅ Marked as Applied: ${companyName}`);
            removeCurrentJobAndAdvance();
            updateQueueBadges();
        } else {
            const errStr = (typeof data.detail === 'object' && data.detail !== null)
                ? (data.detail.message || JSON.stringify(data.detail))
                : (data.detail || response.statusText);
            alert(`Could not mark as applied:\n\n${errStr}`);
        }
    } catch (err) {
        console.error('Error marking staging job applied:', err);
        alert(`Network error marking job applied: ${err.message}`);
    } finally {
        if (btn) {
            btn.innerText = origText;
            btn.disabled = false;
        }
    }
}

async function markApprovedJobApplied(jobId, btnElement) {
    const job = approvedJobs.find(j => j.job_id === jobId);
    const companyName = job ? job.company : 'Company';
    const jobTitle = job ? job.title : 'this role';

    const confirmed = confirm(`Confirm Submission:\n\nHave you submitted your application for ${jobTitle} @ ${companyName}?\n\nClick OK to record as applied and move to tracking.`);
    if (!confirmed) return;

    const origText = btnElement ? btnElement.innerText : '';
    if (btnElement) {
        btnElement.innerText = '⏳ Saving...';
        btnElement.disabled = true;
    }

    try {
        let response = await fetch(`/api/tracking/mark-applied/${jobId}`, {
            method: 'POST'
        });
        let data = await response.json();

        // If automated submission verification was not met (HTTP 412), offer manual override
        if (response.status === 412) {
            const errorMsg = (typeof data.detail === 'object' && data.detail !== null)
                ? (data.detail.message || data.detail.error || 'No automated submission confirmation log found.')
                : (data.detail || 'Application confirmation screen not verified.');
            const forceConfirm = confirm(`${errorMsg}\n\nDid you submit this application manually (e.g. via referral or company website)?\n\nClick OK to record as applied anyway (manual override).`);
            if (forceConfirm) {
                response = await fetch(`/api/tracking/mark-applied/${jobId}?force=true`, {
                    method: 'POST'
                });
                data = await response.json();
            }
        }

        if (response.ok) {
            showToast(`✅ Saved to Applied Tracking: ${companyName}`);

            const card = document.getElementById(`approved-card-${jobId}`);
            if (card) {
                card.style.opacity = '0';
                card.style.transform = 'scale(0.95)';
                setTimeout(() => card.remove(), 250);
            }
            approvedJobs = approvedJobs.filter(j => j.job_id !== jobId);
            approvedCount = approvedJobs.length;
            updateQueueBadges();

            if (approvedJobs.length === 0) {
                const emptyEl = document.getElementById('approved-empty-state');
                if (emptyEl) emptyEl.classList.remove('hidden');
            }
        } else {
            const errStr = (typeof data.detail === 'object' && data.detail !== null)
                ? (data.detail.message || JSON.stringify(data.detail))
                : (data.detail || response.statusText);
            alert(`Could not mark as applied:\n\n${errStr}`);
        }
    } catch (err) {
        console.error('Error marking approved job applied:', err);
        alert(`Network error: ${err.message}`);
    } finally {
        if (btnElement) {
            btnElement.innerText = origText;
            btnElement.disabled = false;
        }
    }
}

let latestFunnelAnalytics = {};

async function loadAppliedTracking() {
    const loadingEl = document.getElementById('tracking-loading');
    const listContainer = document.getElementById('tracking-jobs-list');
    const emptyEl = document.getElementById('tracking-empty-state');

    if (loadingEl) loadingEl.classList.remove('hidden');
    if (listContainer) listContainer.innerHTML = '';
    if (emptyEl) emptyEl.classList.add('hidden');

    try {
        const response = await fetch('/api/tracking/applied');
        const data = await response.json();
        trackedApplications = data.applications || [];

        // Update KPIs with Funnel Metrics
        const stats = data.stats || {};
        const funnel = stats.funnel || {};
        latestFunnelAnalytics = funnel;
        const kpiTotal = document.getElementById('kpi-total-applied');
        const kpiToday = document.getElementById('kpi-today-applied');
        const kpiScreens = document.getElementById('kpi-total-screens');
        const kpiScreenRate = document.getElementById('kpi-screen-rate');
        const kpiOffers = document.getElementById('kpi-total-offers');
        const badgeCount = document.getElementById('tracking-count');

        if (kpiTotal) kpiTotal.innerText = stats.total_applied || trackedApplications.length;
        if (kpiToday) kpiToday.innerText = stats.applied_today || 0;
        if (kpiScreens) kpiScreens.innerText = funnel.total_interviews_or_screens || 0;
        if (kpiScreenRate) kpiScreenRate.innerText = `${funnel.application_to_screen_rate_pct || 0.0}%`;
        if (kpiOffers) kpiOffers.innerText = funnel.offers || 0;
        if (badgeCount) badgeCount.innerText = stats.total_applied || trackedApplications.length;

        renderAnalyticsEngine(funnel, trackedApplications);
        populateQuickInterviewSelector(trackedApplications);

        if (loadingEl) loadingEl.classList.add('hidden');

        if (trackedApplications.length === 0) {
            if (emptyEl) emptyEl.classList.remove('hidden');
        } else {
            filterTrackingJobs();
        }
    } catch (error) {
        console.error('Error fetching applied tracking:', error);
        if (loadingEl) loadingEl.classList.add('hidden');
    }
}

function populateQuickInterviewSelector(apps) {
    const selectEl = document.getElementById('quick-interview-job-select');
    if (!selectEl) return;
    const currentVal = selectEl.value;
    selectEl.innerHTML = '<option value="">-- Select Applied Organization / Role --</option>';
    (apps || []).forEach(app => {
        const opt = document.createElement('option');
        opt.value = app.job_id;
        const stageTag = (app.funnel_stage && app.funnel_stage !== 'APPLIED') ? ` [${app.funnel_stage}]` : '';
        opt.textContent = `${app.company_name || 'Unknown'} — ${app.job_title || 'SDET'}${stageTag}`;
        selectEl.appendChild(opt);
    });
    if (currentVal) selectEl.value = currentVal;
}

function renderAnalyticsEngine(funnel, apps) {
    if (!funnel) return;
    const speed = funnel.speed_analytics || {};
    const turnover = funnel.interview_turnover || {};
    const topics = (funnel.topic_analytics && funnel.topic_analytics.top_topics) || [];
    const vf = funnel.value_and_frequency || {};
    const pv = vf.portfolio_value || {};

    // Header badge
    const sniperBadge = document.getElementById('analytics-sniper-badge');
    if (sniperBadge) {
        const pct = speed.under_24h_pct !== undefined ? speed.under_24h_pct : 0;
        const cnt = speed.under_24h_count !== undefined ? speed.under_24h_count : 0;
        sniperBadge.innerText = `⚡ <24h Sniper Share: ${pct}% (${cnt} apps)`;
    }

    // 1. Interview Turnover & Selected Orgs
    const turnoverSummary = document.getElementById('analytics-turnover-summary');
    const interviewedOrgs = turnover.interviewed_orgs || [];
    if (turnoverSummary) {
        const rate = funnel.application_to_screen_rate_pct || 0;
        turnoverSummary.innerText = `${interviewedOrgs.length} Orgs (${rate}% Turnover)`;
    }

    const orgsListEl = document.getElementById('analytics-interviewed-orgs-list');
    if (orgsListEl) {
        if (interviewedOrgs.length === 0) {
            orgsListEl.innerHTML = `<span style="font-size: 0.78rem; color: #64748b;">No interview stages logged yet. Select an organization above or change any card's stage to Recruiter Screen / Tech Round to track interview turnover.</span>`;
        } else {
            orgsListEl.innerHTML = interviewedOrgs.map(org => {
                const hrs = org.posted_to_applied_hours !== null && org.posted_to_applied_hours !== undefined
                    ? `${org.posted_to_applied_hours}h lag`
                    : 'N/A lag';
                const notesHtml = org.notes
                    ? `<div style="font-size: 0.72rem; color: #cbd5e1; margin-top: 2px;">📝 ${escapeHtml(org.notes)}</div>`
                    : '';
                const topicTags = (org.topics || []).slice(0, 4).map(t =>
                    `<span style="font-size:0.65rem; padding:1px 5px; border-radius:4px; background:rgba(168,85,247,0.18); color:#e9d5ff;">${escapeHtml(t)}</span>`
                ).join(' ');
                return `
                    <div style="padding: 6px 8px; border-radius: 6px; background: rgba(15, 23, 42, 0.65); border: 1px solid rgba(16, 185, 129, 0.25); display: flex; flex-direction: column; gap: 2px;">
                        <div style="display: flex; justify-content: space-between; align-items: center; gap: 6px;">
                            <strong style="font-size: 0.8rem; color: #ecfdf5;">🏢 ${escapeHtml(org.company_name)} <span style="font-weight:400; color:#94a3b8;">— ${escapeHtml(org.job_title)}</span></strong>
                            <div style="display: flex; gap: 4px; align-items: center;">
                                <span style="font-size: 0.68rem; padding: 1px 6px; border-radius: 4px; background: rgba(56, 189, 248, 0.15); color: #38bdf8;">${hrs}</span>
                                <span style="font-size: 0.68rem; padding: 1px 6px; border-radius: 4px; background: rgba(16, 185, 129, 0.2); color: #34d399; font-weight: 600;">${escapeHtml(org.funnel_stage)}</span>
                            </div>
                        </div>
                        ${notesHtml}
                        ${topicTags ? `<div style="display:flex; gap:4px; flex-wrap:wrap; margin-top:2px;">${topicTags}</div>` : ''}
                    </div>
                `;
            }).join('');
        }
    }

    const trackBarsEl = document.getElementById('analytics-track-turnover-bars');
    if (trackBarsEl) {
        const byTrack = turnover.by_track || {};
        const dvs = turnover.dream_vs_standard || {};
        const rows = [];
        Object.keys(byTrack).forEach(tk => {
            const d = byTrack[tk];
            rows.push({
                label: tk.replace('TRACK_', 'T').replace(/_/g, ' '),
                applied: d.applied || 0,
                interviewed: d.interviewed || 0,
                pct: d.turnover_pct || 0
            });
        });
        if (dvs.dream) {
            rows.push({
                label: '⭐ Dream Watchlist Orgs',
                applied: dvs.dream.applied || 0,
                interviewed: dvs.dream.interviewed || 0,
                pct: dvs.dream.turnover_pct || 0
            });
        }
        trackBarsEl.innerHTML = rows.slice(0, 5).map(r => `
            <div style="display: flex; justify-content: space-between; align-items: center; font-size: 0.74rem; color: #cbd5e1; padding: 2px 4px;">
                <span>${escapeHtml(r.label)} <span style="color:#64748b;">(${r.applied} apps)</span></span>
                <span style="font-weight: 600; color: ${r.interviewed > 0 ? '#34d399' : '#94a3b8'};">${r.interviewed} intv (${r.pct}%)</span>
            </div>
        `).join('');
    }

    // 2. Posted vs Applied Latency
    const medianEl = document.getElementById('analytics-median-latency');
    if (medianEl) {
        const med = speed.median_hours !== null && speed.median_hours !== undefined ? `${speed.median_hours}h` : 'N/A';
        medianEl.innerText = `Median: ${med} | <24h: ${speed.under_24h_pct || 0}%`;
    }
    const bucketsEl = document.getElementById('analytics-speed-buckets');
    if (bucketsEl) {
        const b = speed.buckets || {};
        const bucketMeta = [
            { key: '<6h', label: '⚡ <6h (Top 2% Early)', color: '#10b981', filter: 'SPEED:<6h' },
            { key: '6-24h', label: '🔥 6–24h (Top 5% Sniper)', color: '#38bdf8', filter: 'SPEED:6-24h' },
            { key: '24-72h', label: '⏱️ 24–72h (3-Day Window)', color: '#f59e0b', filter: 'SPEED:24-72h' },
            { key: '>72h', label: '🐢 >72h (Older Backlog)', color: '#94a3b8', filter: '' }
        ];
        bucketsEl.innerHTML = bucketMeta.map(meta => {
            const item = b[meta.key] || { count: 0, pct_of_measured: 0, interviewed: 0, turnover_pct: 0 };
            const barWidth = Math.min(100, Math.max(4, item.pct_of_measured || 0));
            const clickAttr = meta.filter ? `onclick="applyQuickTrackFilter('${meta.filter}')" style="cursor:pointer;" title="Click to filter cards by ${meta.key}"` : '';
            return `
                <div ${clickAttr}>
                    <div style="display: flex; justify-content: space-between; font-size: 0.75rem; color: #e2e8f0; margin-bottom: 2px;">
                        <span>${meta.label}</span>
                        <span><strong>${item.count}</strong> (${item.pct_of_measured}%) · <span style="color:#34d399;">${item.turnover_pct}% intv</span></span>
                    </div>
                    <div style="width: 100%; height: 6px; background: rgba(15, 23, 42, 0.8); border-radius: 4px; overflow: hidden;">
                        <div style="width: ${barWidth}%; height: 100%; background: ${meta.color}; border-radius: 4px;"></div>
                    </div>
                </div>
            `;
        }).join('');
    }

    // 3. Most Sought-Out SDET / AI QA Topics
    const topicsEl = document.getElementById('analytics-top-topics');
    if (topicsEl) {
        if (topics.length === 0) {
            topicsEl.innerHTML = '<span style="font-size: 0.78rem; color: #64748b;">No topics extracted yet.</span>';
        } else {
            topicsEl.innerHTML = topics.map(t => {
                const intvBadge = t.interview_count > 0 ? ` <span style="color:#34d399; font-weight:700;">· 🎯${t.interview_count}</span>` : '';
                return `
                    <button onclick="filterByTopic('${escapeHtml(t.topic)}')"
                        style="background: rgba(168, 85, 247, 0.14); color: #e9d5ff; border: 1px solid rgba(168, 85, 247, 0.32); border-radius: 999px; padding: 3px 9px; font-size: 0.73rem; cursor: pointer; display: inline-flex; align-items: center; gap: 4px; transition: all 0.15s;"
                        title="Click to filter applications demanding ${escapeHtml(t.topic)}">
                        <span>${escapeHtml(t.topic)}</span>
                        <span style="color: #c084fc; font-weight: 600;">${t.count} (${t.pct_of_apps}%)</span>
                        ${intvBadge}
                    </button>
                `;
            }).join('');
        }
    }

    // 4. Job Value, Frequency & Strategic Inference Base
    const dreamMixEl = document.getElementById('analytics-dream-mix');
    if (dreamMixEl) {
        dreamMixEl.innerText = `Dream Orgs: ${pv.dream_org_pct || 0}% (${pv.dream_org_count || 0})`;
    }
    const valuePillsEl = document.getElementById('analytics-value-pills');
    if (valuePillsEl) {
        valuePillsEl.innerHTML = `
            <span style="font-size: 0.72rem; padding: 3px 8px; border-radius: 6px; background: rgba(245, 158, 11, 0.15); color: #fcd34d; border: 1px solid rgba(245, 158, 11, 0.3);">
                ⭐ Dream Enterprise: <strong>${pv.dream_org_pct || 0}%</strong>
            </span>
            <span style="font-size: 0.72rem; padding: 3px 8px; border-radius: 6px; background: rgba(168, 85, 247, 0.15); color: #d8b4fe; border: 1px solid rgba(168, 85, 247, 0.3);">
                🤖 AI / LLM Eval Roles: <strong>${pv.ai_role_pct || 0}% (${pv.ai_role_count || 0})</strong>
            </span>
            <span style="font-size: 0.72rem; padding: 3px 8px; border-radius: 6px; background: rgba(16, 185, 129, 0.15); color: #6ee7b7; border: 1px solid rgba(16, 185, 129, 0.3);">
                🎯 Direct ATS Portals: <strong>${pv.direct_ats_pct || 0}% (${pv.direct_ats_count || 0})</strong>
            </span>
            <span onclick="applyQuickTrackFilter('TRACK_4_GLOBAL_REMOTE')" style="cursor:pointer; font-size: 0.72rem; padding: 3px 8px; border-radius: 6px; background: rgba(56, 189, 248, 0.15); color: #7dd3fc; border: 1px solid rgba(56, 189, 248, 0.3);" title="Filter Track 4 Global Remote (USD/GBP/EUR) Roles">
                🌍 Track 4 Global Remote: <strong>${pv.global_remote_pct || 0}% (${pv.global_remote_count || 0})</strong>
            </span>
        `;
    }
    const inferencesEl = document.getElementById('analytics-inferences-list');
    if (inferencesEl) {
        const inferences = vf.inferences || [];
        inferencesEl.innerHTML = inferences.map(inf => `
            <div style="padding: 5px 8px; border-radius: 6px; background: rgba(15, 23, 42, 0.55); border-left: 3px solid #f59e0b;">
                💡 ${escapeHtml(inf)}
            </div>
        `).join('');
    }
}

function escapeHtml(str) {
    return String(str || '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function toggleAnalyticsBody() {
    const body = document.getElementById('analytics-engine-body');
    const btn = document.getElementById('btn-toggle-analytics');
    if (!body) return;
    const isHidden = body.style.display === 'none';
    body.style.display = isHidden ? 'block' : 'none';
    if (btn) btn.innerText = isHidden ? '▾ Collapse' : '▸ Expand';
}

function toggleInterviewedOnlyFilter() {
    const stageSelect = document.getElementById('tracking-stage-filter');
    if (!stageSelect) return;
    if (stageSelect.value === 'INTERVIEWED_ANY') {
        stageSelect.value = '';
        showToast('Showing all applied organizations');
    } else {
        stageSelect.value = 'INTERVIEWED_ANY';
        showToast('Showing only organizations you interviewed with');
    }
    filterTrackingJobs();
}

function applyQuickTrackFilter(filterVal) {
    const trackSelect = document.getElementById('tracking-track-filter');
    if (!trackSelect) return;
    trackSelect.value = trackSelect.value === filterVal ? '' : filterVal;
    filterTrackingJobs();
}

function filterByTopic(topic) {
    const input = document.getElementById('tracking-search');
    if (!input) return;
    if (input.value.toLowerCase() === topic.toLowerCase()) {
        input.value = '';
    } else {
        input.value = topic;
    }
    filterTrackingJobs();
}

async function submitQuickInterviewLog() {
    const jobSelect = document.getElementById('quick-interview-job-select');
    const stageSelect = document.getElementById('quick-interview-stage-select');
    const notesInput = document.getElementById('quick-interview-notes');
    const jobId = jobSelect ? jobSelect.value : '';
    const stage = stageSelect ? stageSelect.value : 'RECRUITER_SCREEN';
    const notes = notesInput ? notesInput.value.trim() : '';

    if (!jobId) {
        showToast('Please select an applied organization first', 'error');
        return;
    }
    await updateApplicationStage(jobId, stage, notes);
    if (notesInput) notesInput.value = '';
}

async function saveCardInterviewNotes(jobId) {
    const app = trackedApplications.find(a => a.job_id === jobId);
    const stageSelect = document.getElementById(`stage-select-${jobId}`);
    const notesInput = document.getElementById(`notes-input-${jobId}`);
    const stage = stageSelect ? stageSelect.value : (app ? app.funnel_stage : 'APPLIED');
    const notes = notesInput ? notesInput.value.trim() : '';
    await updateApplicationStage(jobId, stage, notes);
}

function renderTrackingGrid(apps) {
    const listContainer = document.getElementById('tracking-jobs-list');
    const emptyEl = document.getElementById('tracking-empty-state');
    if (!listContainer) return;
    listContainer.innerHTML = '';

    if (!apps || apps.length === 0) {
        if (emptyEl) emptyEl.classList.remove('hidden');
        return;
    }
    if (emptyEl) emptyEl.classList.add('hidden');

    apps.forEach(app => {
        const card = document.createElement('div');
        card.className = 'tracking-card';
        card.id = `tracking-card-${app.job_id}`;

        const badgeInfo = formatSourceBadge(app.source, app.application_type);

        // Format applied timestamp
        let formattedDate = 'Recently';
        if (app.applied_at) {
            try {
                const d = new Date(app.applied_at);
                formattedDate = d.toLocaleString(undefined, {
                    month: 'short',
                    day: 'numeric',
                    hour: '2-digit',
                    minute: '2-digit'
                });
            } catch (e) {
                formattedDate = app.applied_at;
            }
        }

        const appStage = (app.funnel_stage || 'APPLIED').toUpperCase();
        const statusClass = app.is_interviewed || (app.status || 'applied').toLowerCase().includes('interview')
            ? 'interview'
            : (app.status || 'applied').toLowerCase().includes('submitted')
                ? 'submitted'
                : 'applied';

        const statusDisplay = app.is_interviewed
            ? `🎯 ${appStage.replace(/_/g, ' ')}`
            : (app.status || 'Applied').replace(/_/g, ' ').toUpperCase();
        const hasPdf = Boolean(app.resume_path);
        const jobUrl = app.job_url || '#';
        const dreamHtml = app.is_dream_org ? '<span class="dream-pill">⭐ Dream Org</span>' : '';
        const trackHtml = app.discovery_track ? `<span class="track-pill" style="font-size: 0.72rem; padding: 2px 7px; border-radius: 4px; background: rgba(59, 130, 246, 0.15); color: #60a5fa; border: 1px solid rgba(59, 130, 246, 0.3); font-weight: 500;">${app.discovery_track.replace(/_/g, ' ')}</span>` : '';
        const channelHtml = app.discovery_channel ? `<span class="channel-pill" style="font-size: 0.7rem; padding: 2px 6px; border-radius: 4px; background: rgba(16, 185, 129, 0.12); color: #34d399; border: 1px solid rgba(16, 185, 129, 0.25); font-weight: 500;">#${app.discovery_channel}</span>` : '';
        const modeLabel = (app.application_mode || 'batch_autofill').replace(/_/g, ' ');
        const modeHtml = `<span class="mode-pill" style="font-size: 0.7rem; padding: 2px 6px; border-radius: 4px; background: rgba(168, 85, 247, 0.12); color: #c084fc; border: 1px solid rgba(168, 85, 247, 0.25); font-weight: 500;">${modeLabel}</span>`;

        const speedBucket = app.speed_bucket || 'unknown';
        const speedColor = speedBucket === '<6h'
            ? 'background: rgba(16, 185, 129, 0.18); color: #34d399; border: 1px solid rgba(16, 185, 129, 0.35);'
            : speedBucket === '6-24h'
                ? 'background: rgba(56, 189, 248, 0.16); color: #38bdf8; border: 1px solid rgba(56, 189, 248, 0.35);'
                : speedBucket === '24-72h'
                    ? 'background: rgba(245, 158, 11, 0.15); color: #fbbf24; border: 1px solid rgba(245, 158, 11, 0.3);'
                    : 'background: rgba(148, 163, 184, 0.12); color: #94a3b8; border: 1px solid rgba(148, 163, 184, 0.25);';
        const speedHtml = app.speed_label
            ? `<span style="font-size: 0.7rem; padding: 2px 7px; border-radius: 4px; font-weight: 600; ${speedColor}" title="Posted to Applied Latency">${escapeHtml(app.speed_label)}</span>`
            : '';

        const topicsList = (app.extracted_topics || []).slice(0, 6);
        const topicsHtml = topicsList.length > 0
            ? `<div style="display: flex; flex-wrap: wrap; gap: 4px; margin-top: 8px;">
                ${topicsList.map(t => `<span onclick="filterByTopic('${escapeHtml(t)}')" style="cursor:pointer; font-size: 0.68rem; padding: 1px 6px; border-radius: 4px; background: rgba(168, 85, 247, 0.12); color: #d8b4fe; border: 1px solid rgba(168, 85, 247, 0.25);">${escapeHtml(t)}</span>`).join('')}
               </div>`
            : '';

        card.innerHTML = `
            <div>
                <div class="tracking-card-header">
                    <div class="tracking-company-title">
                        <h3>${escapeHtml(app.company_name || 'Unknown Company')}</h3>
                        <p>${escapeHtml(app.job_title || 'Software Engineer')}</p>
                    </div>
                    <div class="tracking-badge-group">
                        ${dreamHtml}
                        ${speedHtml}
                        ${trackHtml}
                        ${channelHtml}
                        ${modeHtml}
                        <span class="source-pill ${badgeInfo.cssClass}">${badgeInfo.label}</span>
                        <span class="status-pill ${statusClass}">${statusDisplay}</span>
                    </div>
                </div>
                <div class="tracking-meta">
                    <span>🕒 Applied: <strong>${formattedDate}</strong></span>
                    <span>🆔 ID: <code>${app.job_id}</code></span>
                </div>
                ${topicsHtml}
                <div class="tracking-stage-row" style="margin-top: 10px; padding: 8px 10px; background: rgba(15,23,42,0.5); border-radius: 8px; display: flex; flex-direction: column; gap: 6px; border: 1px solid rgba(255,255,255,0.06);">
                    <div style="display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;">
                        <div style="display: flex; align-items: center; gap: 6px;">
                            <span style="font-size: 0.8rem; color: #94a3b8; font-weight: 500;">Interview / Funnel Stage:</span>
                            <select id="stage-select-${app.job_id}" onchange="updateApplicationStage('${app.job_id}', this.value)" style="background: rgba(30, 41, 59, 0.95); color: #f1f5f9; border: 1px solid rgba(255,255,255,0.18); border-radius: 6px; padding: 3px 8px; font-size: 0.8rem; cursor: pointer; outline: none;">
                                <option value="APPLIED" ${appStage === 'APPLIED' ? 'selected' : ''}>📥 Applied</option>
                                <option value="ACKNOWLEDGED" ${appStage === 'ACKNOWLEDGED' ? 'selected' : ''}>📨 Acknowledged</option>
                                <option value="RECRUITER_SCREEN" ${appStage === 'RECRUITER_SCREEN' ? 'selected' : ''}>📞 Recruiter Screen</option>
                                <option value="TECH_ASSESSMENT" ${appStage === 'TECH_ASSESSMENT' ? 'selected' : ''}>💻 Tech Assessment / OA</option>
                                <option value="TECH_ROUND_1" ${appStage === 'TECH_ROUND_1' ? 'selected' : ''}>🧪 Tech Round 1</option>
                                <option value="SYSTEM_DESIGN" ${appStage === 'SYSTEM_DESIGN' ? 'selected' : ''}>🏛️ System Design / Arch</option>
                                <option value="HIRING_MANAGER" ${appStage === 'HIRING_MANAGER' ? 'selected' : ''}>👥 Hiring Manager</option>
                                <option value="OFFER" ${appStage === 'OFFER' ? 'selected' : ''}>🎉 Offer</option>
                                <option value="REJECTED" ${appStage === 'REJECTED' ? 'selected' : ''}>❌ Rejected</option>
                                <option value="GHOSTED" ${appStage === 'GHOSTED' ? 'selected' : ''}>👻 Ghosted</option>
                            </select>
                        </div>
                    </div>
                    <div style="display: flex; gap: 6px; align-items: center;">
                        <input type="text" id="notes-input-${app.job_id}" value="${escapeHtml(app.notes || '')}" placeholder="Interview topics asked / round notes (e.g. Playwright, Kafka, System Design)..."
                            style="flex: 1; background: rgba(15, 23, 42, 0.85); color: #e2e8f0; border: 1px solid rgba(255,255,255,0.12); border-radius: 6px; padding: 4px 8px; font-size: 0.76rem; outline: none;">
                        <button onclick="saveCardInterviewNotes('${app.job_id}')" class="btn-secondary-sm" style="padding: 4px 8px; font-size: 0.74rem; cursor: pointer; white-space: nowrap;">
                            💾 Save Notes
                        </button>
                    </div>
                </div>
            </div>
            <div class="tracking-footer">
                <div class="tracking-footer-actions">
                    <a href="/api/pdf/${app.job_id}" target="_blank" class="btn-pdf" ${hasPdf ? '' : 'style="display:none;"'}>
                        📄 View Tailored PDF
                    </a>
                    ${jobUrl && jobUrl !== '#' ? `<a href="${jobUrl}" target="_blank" class="btn-secondary-sm" style="text-decoration:none; display:inline-flex; align-items:center; gap:4px;">🔗 Job Posting ↗</a>` : ''}
                </div>
                <button class="btn-discard" title="Delete from tracking archive" onclick="deleteTrackedApplication('${app.job_id}', this)">
                    🗑️
                </button>
            </div>
        `;
        listContainer.appendChild(card);
    });
}

async function updateApplicationStage(jobId, newStage, explicitNotes = undefined) {
    try {
        const notesEl = document.getElementById(`notes-input-${jobId}`);
        const notesToSend = explicitNotes !== undefined ? explicitNotes : (notesEl ? notesEl.value.trim() : '');
        const response = await fetch(`/api/tracking/update-stage/${jobId}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ stage: newStage, notes: notesToSend })
        });
        if (response.ok) {
            showToast(`Updated ${jobId} → ${newStage.replace(/_/g, ' ')}`);
            await loadAppliedTracking();
        } else {
            showToast('Failed to update funnel stage', 'error');
        }
    } catch (e) {
        console.error('Error updating funnel stage:', e);
        showToast('Error updating funnel stage', 'error');
    }
}

function filterTrackingJobs() {
    const input = document.getElementById('tracking-search');
    const stageSelect = document.getElementById('tracking-stage-filter');
    const trackSelect = document.getElementById('tracking-track-filter');
    const query = input ? input.value.toLowerCase().trim() : '';
    const selectedStage = stageSelect ? stageSelect.value.toUpperCase().trim() : '';
    const selectedTrackOrMode = trackSelect ? trackSelect.value.trim() : '';

    const interviewSet = new Set([
        'RECRUITER_SCREEN', 'TECH_ASSESSMENT', 'TECH_ROUND_1',
        'SYSTEM_DESIGN', 'HIRING_MANAGER', 'OFFER'
    ]);

    const filtered = trackedApplications.filter(app => {
        // Stage filter
        const appStage = (app.funnel_stage || 'APPLIED').toUpperCase();
        if (selectedStage === 'INTERVIEWED_ANY') {
            if (!interviewSet.has(appStage) && !app.is_interviewed) {
                return false;
            }
        } else if (selectedStage && appStage !== selectedStage) {
            return false;
        }
        // Track / Mode / Speed / Dream filter
        if (selectedTrackOrMode) {
            if (selectedTrackOrMode.startsWith('MODE:')) {
                const targetMode = selectedTrackOrMode.replace('MODE:', '').toLowerCase();
                if ((app.application_mode || 'batch_autofill').toLowerCase() !== targetMode) {
                    return false;
                }
            } else if (selectedTrackOrMode.startsWith('SPEED:')) {
                const targetBucket = selectedTrackOrMode.replace('SPEED:', '');
                if ((app.speed_bucket || '') !== targetBucket) {
                    return false;
                }
            } else if (selectedTrackOrMode === 'DREAM_ONLY') {
                if (!app.is_dream_org) {
                    return false;
                }
            } else if ((app.discovery_track || '').toUpperCase() !== selectedTrackOrMode.toUpperCase()) {
                return false;
            }
        }
        if (!query) return true;

        const comp = (app.company_name || '').toLowerCase().includes(query);
        const title = (app.job_title || '').toLowerCase().includes(query);
        const badgeInfo = formatSourceBadge(app.source, app.application_type);
        const src = (app.source || '').toLowerCase().includes(query) || badgeInfo.label.toLowerCase().includes(query);
        const track = (app.discovery_track || '').toLowerCase().includes(query);
        const channel = (app.discovery_channel || '').toLowerCase().includes(query);
        const mode = (app.application_mode || '').toLowerCase().includes(query);
        const status = (app.status || '').toLowerCase().includes(query);
        const stage = appStage.toLowerCase().includes(query);
        const jobId = (app.job_id || '').toLowerCase().includes(query);
        const notesMatch = (app.notes || '').toLowerCase().includes(query);
        const topicMatch = (app.extracted_topics || []).some(t => t.toLowerCase().includes(query));
        return comp || title || src || track || channel || mode || status || stage || jobId || notesMatch || topicMatch;
    });
    renderTrackingGrid(filtered);
}

async function deleteTrackedApplication(jobId, btnElement) {
    if (!confirm(`Remove application #${jobId} from tracking archive?`)) return;

    try {
        const response = await fetch(`/api/tracking/${jobId}`, { method: 'DELETE' });
        if (response.ok) {
            trackedApplications = trackedApplications.filter(a => a.job_id !== jobId);
            const card = document.getElementById(`tracking-card-${jobId}`);
            if (card) {
                card.style.opacity = '0';
                card.style.transform = 'scale(0.95)';
                setTimeout(() => card.remove(), 250);
            }
            showToast('Application removed from tracking archive');
            updateQueueBadges();
            const kpiTotal = document.getElementById('kpi-total-applied');
            if (kpiTotal) kpiTotal.innerText = trackedApplications.length;
            if (trackedApplications.length === 0) {
                const emptyEl = document.getElementById('tracking-empty-state');
                if (emptyEl) emptyEl.classList.remove('hidden');
            }
        } else {
            alert('Failed to remove application.');
        }
    } catch (e) {
        console.error('Error deleting tracked application:', e);
    }
}

// --- SPRINT 3: Referral Reconnaissance & Dual-Funnel Routing ---
let currentReferralPack = null;
let currentReferralFormat = 'connection';
let currentReferralJobId = null;
let pendingColdApplyCallback = null;

function openReferralModalCurrentJob() {
    const job = currentJobs[currentJobIndex];
    if (!job) return;
    openReferralModal(job.job_id);
}

async function openReferralModal(jobId) {
    currentReferralJobId = jobId;
    currentReferralFormat = 'connection';
    const modal = document.getElementById('referral-modal');
    if (!modal) return;
    modal.classList.remove('hidden');

    const statusEl = document.getElementById('referral-log-status');
    const textarea = document.getElementById('referral-note-text');
    const recipientInput = document.getElementById('referral-recipient-input');

    if (recipientInput) recipientInput.value = '';
    if (statusEl) statusEl.innerText = 'Fetching live reconnaissance pack...';
    if (textarea) textarea.value = 'Generating tailored referral note...';

    await fetchAndRenderReferralPack(jobId, 'there');
}

async function fetchAndRenderReferralPack(jobId, recipientName) {
    try {
        const response = await fetch(`/api/referral/generate/${jobId}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ recipient_name: recipientName })
        });
        const data = await response.json();
        if (response.ok && data.referral_pack) {
            currentReferralPack = data.referral_pack;
            renderReferralModalData();
        } else {
            alert(`Referral Error: ${data.detail || 'Could not generate pack'}`);
            closeReferralModal();
        }
    } catch (e) {
        console.error('Error fetching referral pack:', e);
        alert('Network error generating referral pack.');
    }
}

function renderReferralModalData() {
    if (!currentReferralPack) return;
    const p = currentReferralPack;

    const heading = document.getElementById('referral-modal-heading');
    if (heading) heading.innerText = `Referral Pitch: ${p.company_name}`;

    const subtitle = document.getElementById('referral-job-subtitle');
    if (subtitle) {
        const jobUrlHtml = p.job_url ? ` • <a href="${p.job_url}" target="_blank" style="color:#60a5fa;text-decoration:underline;">View Job ↗</a>` : '';
        subtitle.innerHTML = `${p.company_name} • ${p.job_title} (Req ID: ${p.requisition_id || 'N/A'})${jobUrlHtml}`;
    }

    // Populate search links
    const urls = p.search_urls || {};
    const linkEm = document.getElementById('link-search-em');
    if (linkEm && urls.engineering_managers) linkEm.href = urls.engineering_managers;

    const linkQa = document.getElementById('link-search-qa');
    if (linkQa && urls.qa_leads) linkQa.href = urls.qa_leads;

    const linkAlumni = document.getElementById('link-search-alumni');
    if (linkAlumni && urls.alumni) linkAlumni.href = urls.alumni;

    // Populate character count badges
    const connCount = document.getElementById('conn-char-count');
    if (connCount) connCount.innerText = `${p.connection_note_chars}/300`;

    const inmailCount = document.getElementById('inmail-char-count');
    if (inmailCount) inmailCount.innerText = `${p.inmail_pitch_chars}/1000`;

    updateActiveReferralNoteText();
    const statusEl = document.getElementById('referral-log-status');
    if (statusEl) statusEl.innerText = 'Ready to copy and connect';
}

function switchReferralFormat(format) {
    currentReferralFormat = format;
    const tabConn = document.getElementById('tab-format-conn');
    const tabInmail = document.getElementById('tab-format-inmail');

    if (format === 'connection') {
        if (tabConn) tabConn.classList.add('active');
        if (tabInmail) tabInmail.classList.remove('active');
    } else {
        if (tabConn) tabConn.classList.remove('active');
        if (tabInmail) tabInmail.classList.add('active');
    }
    updateActiveReferralNoteText();
}

function updateActiveReferralNoteText() {
    if (!currentReferralPack) return;
    const textarea = document.getElementById('referral-note-text');
    const charIndicator = document.getElementById('char-limit-indicator');
    if (!textarea) return;

    if (currentReferralFormat === 'connection') {
        textarea.value = currentReferralPack.connection_note;
        if (charIndicator) {
            charIndicator.innerText = `LinkedIn Connection Note: ${currentReferralPack.connection_note_chars} / 300 characters`;
            charIndicator.style.color = currentReferralPack.connection_note_chars <= 300 ? '#34d399' : '#f87171';
        }
    } else {
        textarea.value = currentReferralPack.inmail_pitch;
        if (charIndicator) {
            charIndicator.innerText = `LinkedIn InMail Message: ${currentReferralPack.inmail_pitch_chars} / 1000 characters`;
            charIndicator.style.color = currentReferralPack.inmail_pitch_chars <= 1000 ? '#34d399' : '#f87171';
        }
    }
}

let recipientDebounceTimer = null;
function updateReferralRecipient(val) {
    clearTimeout(recipientDebounceTimer);
    recipientDebounceTimer = setTimeout(() => {
        if (currentReferralJobId) {
            fetchAndRenderReferralPack(currentReferralJobId, val || 'there');
        }
    }, 350);
}

function copyReferralNote() {
    const textarea = document.getElementById('referral-note-text');
    if (!textarea || !textarea.value) return;
    navigator.clipboard.writeText(textarea.value).then(() => {
        showToast('Referral note copied to clipboard!');
        const statusEl = document.getElementById('referral-log-status');
        if (statusEl) statusEl.innerText = 'Copied to clipboard ✓';
    }).catch(err => {
        console.error('Clipboard copy failed:', err);
        textarea.select();
        document.execCommand('copy');
        showToast('Copied to clipboard!');
    });
}

async function logReferralOutreachToDb() {
    if (!currentReferralPack || !currentReferralJobId) return;
    const recipientInput = document.getElementById('referral-recipient-input');
    const contactName = recipientInput ? recipientInput.value.trim() : '';

    const payload = {
        job_id: currentReferralJobId,
        company_name: currentReferralPack.company_name,
        job_title: currentReferralPack.job_title,
        requisition_id: currentReferralPack.requisition_id,
        outreach_type: currentReferralFormat === 'connection' ? 'connection_note' : 'inmail',
        note_content: document.getElementById('referral-note-text').value,
        contact_name: contactName || null,
        status: 'SENT'
    };

    try {
        const response = await fetch('/api/referral/log', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        if (response.ok) {
            showToast('Outreach logged to SQLite tracking ledger ✓');
            const statusEl = document.getElementById('referral-log-status');
            if (statusEl) statusEl.innerText = 'Logged as SENT in SQLite ✓';
        } else {
            showToast('Failed to log outreach to database', 'reject');
        }
    } catch (e) {
        console.error('Error logging referral outreach:', e);
    }
}

function closeReferralModal() {
    const modal = document.getElementById('referral-modal');
    if (modal) modal.classList.add('hidden');
    currentReferralPack = null;
    currentReferralJobId = null;
}

function handleReferralModalOverlayClick(e) {
    if (e.target.id === 'referral-modal') {
        closeReferralModal();
    }
}

// --- Dream Org Advisory Modal ---
function showDreamAdvisoryModal(jobId, onOverride) {
    pendingColdApplyCallback = onOverride;
    currentReferralJobId = jobId;
    const modal = document.getElementById('dream-advisory-modal');
    if (modal) modal.classList.remove('hidden');
}

function closeDreamAdvisoryModal() {
    const modal = document.getElementById('dream-advisory-modal');
    if (modal) modal.classList.add('hidden');
    pendingColdApplyCallback = null;
}

function handleDreamAdvisoryOverlayClick(e) {
    if (e.target.id === 'dream-advisory-modal') {
        closeDreamAdvisoryModal();
    }
}

function proceedToReferralFromAdvisory() {
    const jId = currentReferralJobId;
    closeDreamAdvisoryModal();
    if (jId) {
        openReferralModal(jId);
    }
}

function confirmColdApplyOverride() {
    const cb = pendingColdApplyCallback;
    closeDreamAdvisoryModal();
    if (cb && typeof cb === 'function') {
        cb();
    }
}

// ==============================================================================
// Track 3: Recruiter, Lead & Peer Hiring Posts UI Controller
// ==============================================================================

// Helper: XSS-safe HTML Escaping
function escapeHtml(str) {
    if (!str) return '';
    return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#039;');
}

// Helper: Resilient Clipboard Copy
function copyTextToClipboard(text, msg = 'Copied to clipboard!') {
    if (!text) return;
    if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(() => {
            showToast(msg);
        }).catch(() => {
            fallbackCopyText(text, msg);
        });
    } else {
        fallbackCopyText(text, msg);
    }
}

function fallbackCopyText(text, msg) {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    try {
        document.execCommand('copy');
        showToast(msg);
    } catch (e) {
        showToast('Failed to copy', 'error');
    }
    document.body.removeChild(ta);
}

let currentPosts = [];
let currentPostFilter = 'all';
let currentActivePost = null;

async function loadHiringPosts() {
    const loadingEl = document.getElementById('posts-loading');
    const gridEl = document.getElementById('posts-grid');
    const emptyEl = document.getElementById('posts-empty-state');

    if (loadingEl) loadingEl.classList.remove('hidden');
    if (gridEl) gridEl.innerHTML = '';
    if (emptyEl) emptyEl.classList.add('hidden');

    try {
        const resp = await fetch('/api/posts?limit=100');
        if (!resp.ok) throw new Error(`HTTP error ${resp.status}`);
        const data = await resp.json();

        currentPosts = data.posts || [];
        updatePostKpis(data.stats || {});
        updateQueueBadges();

        if (loadingEl) loadingEl.classList.add('hidden');

        if (currentPosts.length === 0) {
            if (emptyEl) emptyEl.classList.remove('hidden');
        } else {
            renderHiringPosts(currentPosts);
        }
    } catch (e) {
        if (loadingEl) loadingEl.classList.add('hidden');
        showToast(`Failed to load hiring posts: ${e.message}`, 'error');
    }
}

function updatePostKpis(stats) {
    const totalEl = document.getElementById('kpi-total-posts');
    const dreamEl = document.getElementById('kpi-dream-posts');
    const freshEl = document.getElementById('kpi-fresh-posts');
    const emailEl = document.getElementById('kpi-email-posts');
    const contactedEl = document.getElementById('kpi-contacted-posts');

    if (totalEl) totalEl.innerText = stats.total_posts || 0;
    if (dreamEl) dreamEl.innerText = stats.dream_orgs || 0;
    if (freshEl) freshEl.innerText = stats.fresh_24h || 0;
    if (emailEl) emailEl.innerText = stats.has_email || 0;
    if (contactedEl) contactedEl.innerText = stats.contacted || 0;
}

function renderHiringPosts(posts) {
    const gridEl = document.getElementById('posts-grid');
    const emptyEl = document.getElementById('posts-empty-state');
    if (!gridEl) return;

    gridEl.innerHTML = '';

    if (!posts || posts.length === 0) {
        if (emptyEl) emptyEl.classList.remove('hidden');
        return;
    }
    if (emptyEl) emptyEl.classList.add('hidden');

    posts.forEach(post => {
        const card = createPostCardElement(post);
        gridEl.appendChild(card);
    });
}

function createPostCardElement(post) {
    const card = document.createElement('div');
    card.className = 'post-card glass-panel';
    card.id = `post-card-${post.post_id}`;

    // Role category badge configuration
    let roleBadge = '🛡️ Engineer';
    let roleClass = 'role-engineer';
    if (post.author_role_category === 'RECRUITER') {
        roleBadge = '🎯 Recruiter';
        roleClass = 'role-recruiter';
    } else if (post.author_role_category === 'LEADER') {
        roleBadge = '👔 Lead / EM';
        roleClass = 'role-leader';
    } else if (post.author_role_category === 'PEER') {
        roleBadge = '👥 Team Peer';
        roleClass = 'role-peer';
    }

    const dreamPill = post.is_dream_org ? '<span class="dream-pill">⭐ Dream Org</span>' : '';
    const statusPill = post.outreach_status === 'DM_SENT' || post.outreach_status === 'CONTACTED'
        ? '<span class="badge badge-success">✓ Contacted</span>'
        : post.outreach_status === 'DISMISSED'
        ? '<span class="badge badge-secondary">Dismissed</span>'
        : '<span class="badge badge-warning">⚡ New Lead</span>';

    // Emails and Links pills
    let actionPillsHtml = '';
    if (post.extracted_emails && post.extracted_emails.length > 0) {
        post.extracted_emails.forEach(email => {
            actionPillsHtml += `<button class="pill-action pill-email" onclick="copyTextToClipboard('${email}', 'Email copied!')" title="Click to copy email">✉️ ${email}</button>`;
        });
    }

    if (post.extracted_job_codes && post.extracted_job_codes.length > 0) {
        post.extracted_job_codes.forEach(code => {
            actionPillsHtml += `<span class="pill-action pill-code">🆔 ${code}</span>`;
        });
    }

    if (post.extracted_links && post.extracted_links.length > 0) {
        post.extracted_links.slice(0, 2).forEach(link => {
            if (!link) return;
            let cleanLink = link.trim();
            const lnkdMatch = cleanLink.match(/https?:\/\/(?:www\.)?lnkd\.in\/([a-zA-Z0-9_-]{5,12})/i);
            if (lnkdMatch) {
                cleanLink = `https://lnkd.in/${lnkdMatch[1]}`;
            } else {
                cleanLink = cleanLink.replace(/[^\x20-\x7E]+.*$/, '').replace(/[.,;:!?)]}+$/, '');
            }
            const domain = cleanLink.replace(/https?:\/\/(www\.)?/, '').split('/')[0];
            actionPillsHtml += `<a href="${cleanLink}" target="_blank" class="pill-action pill-link" title="Open Link">🔗 ${domain} ↗</a>`;
        });
    }

    // Snippet with see more toggle
    const textSnippet = escapeHtml(post.post_text || '');
    const cleanSnippet = textSnippet.length > 320
        ? `${textSnippet.substring(0, 320)}... <span class="snippet-expand" onclick="togglePostSnippet('${post.post_id}')">Read more</span>`
        : textSnippet;

    let postLinkUrl = post.post_url;
    if (postLinkUrl && /\/feed\/update\/[0-9a-f]{8,32}\/?$/i.test(postLinkUrl)) {
        if (post.author_profile_url) {
            postLinkUrl = post.author_profile_url.includes('/company/')
                ? `${post.author_profile_url.replace(/\/+$/, '')}/posts/`
                : `${post.author_profile_url.replace(/\/+$/, '')}/recent-activity/all/`;
        }
    }
    const isFeedOrActivity = postLinkUrl && (postLinkUrl.includes('/recent-activity/') || postLinkUrl.endsWith('/posts/'));
    const postLinkLabel = isFeedOrActivity ? '🔗 View Author Posts ↗' : '🔗 View LinkedIn Post ↗';

    card.innerHTML = `
        <div class="post-card-header">
            <div class="post-author-box">
                <div class="author-avatar">${(post.author_name || 'U')[0].toUpperCase()}</div>
                <div class="author-info">
                    <div class="author-name-row">
                        <span class="author-name">${escapeHtml(post.author_name || 'LinkedIn User')}</span>
                        <span class="author-role-badge ${roleClass}">${roleBadge}</span>
                        ${dreamPill}
                    </div>
                    <div class="author-headline">${escapeHtml(post.author_headline || '')}</div>
                </div>
            </div>
            <div class="post-meta-badges">
                <span class="post-age-badge">🕒 ${post.posted_at_relative || 'Recently'}</span>
                ${statusPill}
            </div>
        </div>

        ${actionPillsHtml ? `<div class="post-action-pills">${actionPillsHtml}</div>` : ''}

        <div class="post-snippet-box" id="post-snippet-${post.post_id}">
            <p class="post-text">${cleanSnippet}</p>
            <p class="post-full-text hidden">${textSnippet} <span class="snippet-expand" onclick="togglePostSnippet('${post.post_id}')">Show less</span></p>
        </div>

        <div class="post-card-footer">
            <div class="post-links-row">
                ${postLinkUrl ? `<a href="${postLinkUrl}" target="_blank" class="post-external-link">${postLinkLabel}</a>` : ''}
                ${post.author_profile_url ? `<a href="${post.author_profile_url}" target="_blank" class="post-external-link">👤 Author Profile ↗</a>` : ''}
            </div>
            <div class="post-action-buttons">
                <button class="btn btn-accent-sm" onclick="openPostOutreachModal('${post.post_id}')">
                    💬 Draft Outreach
                </button>
                <button class="btn btn-secondary-sm" onclick="markPostContacted('${post.post_id}')" title="Mark as Contacted">
                    ✓
                </button>
                <button class="btn btn-secondary-sm" onclick="dismissPost('${post.post_id}')" title="Dismiss Post">
                    ✕
                </button>
            </div>
        </div>
    `;

    return card;
}

function togglePostSnippet(postId) {
    const box = document.getElementById(`post-snippet-${postId}`);
    if (!box) return;
    const shortText = box.querySelector('.post-text');
    const fullText = box.querySelector('.post-full-text');
    if (shortText && fullText) {
        shortText.classList.toggle('hidden');
        fullText.classList.toggle('hidden');
    }
}

function setPostFilter(filterType) {
    currentPostFilter = filterType;
    const buttons = document.querySelectorAll('.filter-pills .filter-pill');
    buttons.forEach(b => b.classList.remove('active'));

    const activeBtn = document.getElementById(`filter-post-${filterType}`);
    if (activeBtn) activeBtn.classList.add('active');

    filterPosts();
}

function filterPosts() {
    const searchVal = (document.getElementById('posts-search')?.value || '').toLowerCase().trim();

    let filtered = currentPosts.filter(p => {
        // Filter pills logic
        if (currentPostFilter === 'fresh') {
            const rel = (p.posted_at_relative || '').toLowerCase();
            if (!(rel.includes('h') || rel.includes('1d') || rel.includes('m'))) return false;
        } else if (currentPostFilter === 'dream') {
            if (!p.is_dream_org) return false;
        } else if (currentPostFilter === 'email') {
            if (!p.extracted_emails || p.extracted_emails.length === 0) return false;
        } else if (currentPostFilter === 'engineer') {
            if (p.author_role_category !== 'ENGINEER' && p.author_role_category !== 'PEER') return false;
        } else if (currentPostFilter === 'leader') {
            if (p.author_role_category !== 'LEADER') return false;
        } else if (currentPostFilter === 'recruiter') {
            if (p.author_role_category !== 'RECRUITER') return false;
        }

        // Search input logic
        if (searchVal) {
            const combined = `${p.author_name} ${p.company_name} ${p.author_headline} ${p.post_text}`.toLowerCase();
            if (!combined.includes(searchVal)) return false;
        }

        return true;
    });

    renderHiringPosts(filtered);
}

async function triggerPostDiscovery() {
    showToast('Starting background LinkedIn post discovery...', 'info');
    try {
        const resp = await fetch('/api/posts/discover', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ date_filter: 'past-24h', max_scrolls: 4, headless: true })
        });
        if (resp.ok) {
            showToast('Post discovery running in background! It will scan fresh content search updates.', 'success');
            setTimeout(loadHiringPosts, 6000);
        } else {
            showToast('Failed to trigger post discovery', 'error');
        }
    } catch (e) {
        showToast(`Discovery error: ${e.message}`, 'error');
    }
}

async function openPostOutreachModal(postId) {
    const target = currentPosts.find(p => p.post_id === postId);
    if (!target) return;
    currentActivePost = target;

    const modal = document.getElementById('post-outreach-modal');
    const heading = document.getElementById('post-modal-heading');
    const subtitle = document.getElementById('post-modal-subtitle');
    const badge = document.getElementById('post-modal-badge');
    const statusBadge = document.getElementById('post-modal-status-badge');

    if (heading) heading.innerText = `Outreach: ${target.author_name}`;
    if (subtitle) subtitle.innerText = `${target.company_name || 'Tech Enterprise'} • ${target.author_headline || ''}`;
    if (statusBadge) statusBadge.innerText = target.outreach_status || 'NEW';

    if (badge) {
        badge.innerText = target.is_dream_org
            ? '⭐ TIER-1 DREAM ORG INBOUND LEAD'
            : target.author_role_category === 'ENGINEER'
            ? '🛡️ ENGINEERING REFERRAL LEAD'
            : '📢 INBOUND POST LEAD';
    }

    // Set links
    const linkAuthor = document.getElementById('post-link-author');
    const linkInmailAuthor = document.getElementById('post-link-inmail-author');
    const linkOrig = document.getElementById('post-link-original');

    let postModalUrl = target.post_url || '';
    if (postModalUrl && /\/feed\/update\/[0-9a-f]{8,32}\/?$/i.test(postModalUrl)) {
        if (target.author_profile_url) {
            postModalUrl = target.author_profile_url.includes('/company/')
                ? `${target.author_profile_url.replace(/\/+$/, '')}/posts/`
                : `${target.author_profile_url.replace(/\/+$/, '')}/recent-activity/all/`;
        }
    }
    if (linkAuthor) linkAuthor.href = target.author_profile_url || target.post_url || '#';
    if (linkInmailAuthor) linkInmailAuthor.href = target.author_profile_url || target.post_url || '#';
    if (linkOrig) linkOrig.href = postModalUrl || target.post_url || '#';

    // Populate DMs via server or fallback
    try {
        const resp = await fetch(`/api/posts/dm/${postId}`, { method: 'POST' });
        if (resp.ok) {
            const data = await resp.json();
            document.getElementById('post-dm-text').value = data.connection_note || target.custom_dm_draft || '';
            document.getElementById('post-inmail-text').value = data.inmail_pitch || target.custom_inmail_draft || '';

            const tabEmail = document.getElementById('post-tab-email');
            if (data.email_draft) {
                if (tabEmail) tabEmail.classList.remove('hidden');
                document.getElementById('post-email-to').innerText = data.email_draft.to;
                document.getElementById('post-email-subject').innerText = data.email_draft.subject;
                document.getElementById('post-email-text').value = data.email_draft.body;
                document.getElementById('post-email-mailto').href = `mailto:${data.email_draft.to}?subject=${encodeURIComponent(data.email_draft.subject)}&body=${encodeURIComponent(data.email_draft.body)}`;
            } else {
                if (tabEmail) tabEmail.classList.add('hidden');
            }
        }
    } catch (e) {
        document.getElementById('post-dm-text').value = target.custom_dm_draft || '';
        document.getElementById('post-inmail-text').value = target.custom_inmail_draft || '';
    }

    updatePostDmCounter();
    updatePostInmailCounter();
    switchPostModalTab('dm');

    if (modal) modal.classList.remove('hidden');
}

function closePostOutreachModal() {
    const modal = document.getElementById('post-outreach-modal');
    if (modal) modal.classList.add('hidden');
    currentActivePost = null;
}

function handlePostModalOverlayClick(e) {
    if (e.target.id === 'post-outreach-modal') {
        closePostOutreachModal();
    }
}

function switchPostModalTab(tab) {
    const tabDm = document.getElementById('post-tab-dm');
    const tabInmail = document.getElementById('post-tab-inmail');
    const tabEmail = document.getElementById('post-tab-email');
    const paneDm = document.getElementById('post-pane-dm');
    const paneInmail = document.getElementById('post-pane-inmail');
    const paneEmail = document.getElementById('post-pane-email');

    [tabDm, tabInmail, tabEmail].forEach(t => t && t.classList.remove('active'));
    [paneDm, paneInmail, paneEmail].forEach(p => p && p.classList.add('hidden'));

    if (tab === 'dm') {
        if (tabDm) tabDm.classList.add('active');
        if (paneDm) paneDm.classList.remove('hidden');
    } else if (tab === 'inmail') {
        if (tabInmail) tabInmail.classList.add('active');
        if (paneInmail) paneInmail.classList.remove('hidden');
    } else if (tab === 'email') {
        if (tabEmail) tabEmail.classList.add('active');
        if (paneEmail) paneEmail.classList.remove('hidden');
    }
}

function updatePostDmCounter() {
    const textEl = document.getElementById('post-dm-text');
    const counterEl = document.getElementById('post-dm-counter');
    if (!textEl || !counterEl) return;
    const len = textEl.value.length;
    counterEl.innerText = `${len} / 300`;
    if (len > 300) {
        counterEl.classList.add('counter-exceeded');
    } else {
        counterEl.classList.remove('counter-exceeded');
    }
}

function updatePostInmailCounter() {
    const textEl = document.getElementById('post-inmail-text');
    const counterEl = document.getElementById('post-inmail-counter');
    if (!textEl || !counterEl) return;
    const len = textEl.value.length;
    counterEl.innerText = `${len} / 1000`;
    if (len > 1000) {
        counterEl.classList.add('counter-exceeded');
    } else {
        counterEl.classList.remove('counter-exceeded');
    }
}

function copyPostDmNote() {
    const textEl = document.getElementById('post-dm-text');
    if (!textEl) return;
    copyTextToClipboard(textEl.value, 'Connection request note copied to clipboard!');
}

function copyPostInmail() {
    const textEl = document.getElementById('post-inmail-text');
    if (!textEl) return;
    copyTextToClipboard(textEl.value, 'InMail pitch copied to clipboard!');
}

function copyPostEmail() {
    const textEl = document.getElementById('post-email-text');
    if (!textEl) return;
    copyTextToClipboard(textEl.value, 'Email body copied to clipboard!');
}

async function markPostModalContacted() {
    if (!currentActivePost) return;
    await markPostContacted(currentActivePost.post_id);
    closePostOutreachModal();
}

async function markPostContacted(postId) {
    try {
        const resp = await fetch('/api/posts/status', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ post_id: postId, status: 'CONTACTED' })
        });
        if (resp.ok) {
            showToast('Lead marked as contacted!', 'success');
            const p = currentPosts.find(item => item.post_id === postId);
            if (p) p.outreach_status = 'CONTACTED';
            renderHiringPosts(currentPosts);
            updateQueueBadges();
        }
    } catch (e) {
        showToast(`Failed to update status: ${e.message}`, 'error');
    }
}

async function dismissPost(postId) {
    try {
        const resp = await fetch(`/api/posts/${postId}`, { method: 'DELETE' });
        if (resp.ok) {
            showToast('Post dismissed', 'info');
            currentPosts = currentPosts.filter(item => item.post_id !== postId);
            renderHiringPosts(currentPosts);
            updateQueueBadges();
        }
    } catch (e) {
        showToast(`Failed to dismiss: ${e.message}`, 'error');
    }
}

// --- Sprint B: Tier-1 Sniper Mode, Availability Override & Referral SLA Badges ---
let cachedSniperConfig = null;

function escapeAttrHtml(val) {
    return String(val ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function formatCompanyTierBadge(tier) {
    const t = String(tier || '').toUpperCase();
    if (t === 'TIER_0_DREAM') return { label: '🏆 TIER-0 DREAM', cssClass: 'tier-0' };
    if (t === 'TIER_1A_FORTRESS') return { label: '🏰 TIER-1A FORTRESS', cssClass: 'tier-1a' };
    if (t === 'TIER_1B_PRODUCT_GCC') return { label: '💎 TIER-1B PRODUCT', cssClass: 'tier-1b' };
    if (t === 'AI_SIGNAL_EXCEPTION') return { label: '🤖 AI QA SIGNAL', cssClass: 'tier-ai' };
    if (t === 'TIER_2_BACKFILL') return { label: '🟡 TIER-2 BACKFILL', cssClass: 'tier-backfill' };
    return null;
}

function formatReferralSlaBadge(sla) {
    if (!sla || !sla.state) return null;
    if (sla.state === 'ALREADY_REFERRED') {
        return { label: '✅ REFERRED', cssClass: 'sla-referred', title: 'Referral submitted — do not double cold-apply' };
    }
    if (sla.state === 'SLA_EXPIRED_AUTO_RELEASED' || sla.sla_expired) {
        return {
            label: '🔓 SLA EXPIRED · COLD APPLY READY',
            cssClass: 'sla-released',
            title: sla.reason || 'Referral SLA expired — auto-graduated to cold apply'
        };
    }
    const rem = Math.max(0, Math.round(Number(sla.remaining_hours || 0)));
    return {
        label: `⏳ REFERRAL HOLD · ${rem}h LEFT`,
        cssClass: 'sla-hold',
        title: sla.reason || `Held for peer/alumni referral (${rem}h remaining in SLA window)`
    };
}

async function fetchSniperConfig() {
    try {
        const resp = await fetch('/api/config/sniper');
        if (!resp.ok) return;
        const data = await resp.json();
        cachedSniperConfig = data;
        const modeEl = document.getElementById('sniper-mode-label');
        const availEl = document.getElementById('sniper-avail-label');
        const pillEl = document.getElementById('sniper-status-pill');
        if (modeEl && data.targeting) {
            modeEl.innerText = String(data.targeting.mode || 'tier1_balanced').toUpperCase().replace(/_/g, '-');
        }
        if (availEl && data.availability) {
            const av = data.availability;
            if (av.is_immediate) {
                availEl.innerText = av.holding_offer ? '🔥 Immediate · Offer' : '🔥 Immediate';
            } else if (av.is_serving_notice) {
                availEl.innerText = `🔥 Serving ${av.remaining_days}d${av.holding_offer ? ' · Offer' : ''}`;
            } else {
                availEl.innerText = `${av.remaining_days}d Notice`;
            }
            if (pillEl) {
                pillEl.classList.toggle('serving-active', Boolean(av.is_serving_notice || av.is_immediate));
            }
        }
    } catch (e) {
        // Non-blocking header pill fetch
    }
}

async function openAvailabilityModal() {
    const modal = document.getElementById('availability-modal');
    if (!modal) return;
    await fetchSniperConfig();
    if (cachedSniperConfig) {
        const avCfg = cachedSniperConfig.availability_config || {};
        const av = cachedSniperConfig.availability || {};
        const tgt = cachedSniperConfig.targeting || {};
        const rt = cachedSniperConfig.routing || {};
        const statusSel = document.getElementById('avail-status-select');
        const lwdInp = document.getElementById('avail-lwd-input');
        const baseInp = document.getElementById('avail-base-days-input');
        const offerChk = document.getElementById('avail-holding-offer-chk');
        const sumEl = document.getElementById('avail-live-summary');
        if (statusSel) statusSel.value = avCfg.status || 'employed_not_serving';
        if (lwdInp) lwdInp.value = avCfg.last_working_day || '';
        if (baseInp) baseInp.value = avCfg.base_notice_days ?? 60;
        if (offerChk) offerChk.checked = Boolean(avCfg.holding_offer);
        if (sumEl) {
            sumEl.innerText = `Mode: ${tgt.mode} | Floor: ${tgt.min_daily_staging_floor}/day | `
                + `SLA: ${rt.referral_sla_hours || 48}h Elite / ${rt.fortress_sla_hours || 72}h Fortress | `
                + `Active Notice: ${av.notice_text} (${av.bucket_label})`;
        }
    }
    modal.classList.remove('hidden');
}

function closeAvailabilityModal() {
    const modal = document.getElementById('availability-modal');
    if (modal) modal.classList.add('hidden');
}

function handleAvailabilityOverlayClick(event) {
    if (event.target && event.target.id === 'availability-modal') {
        closeAvailabilityModal();
    }
}

async function saveAvailabilityOverride() {
    const statusSel = document.getElementById('avail-status-select');
    const lwdInp = document.getElementById('avail-lwd-input');
    const baseInp = document.getElementById('avail-base-days-input');
    const offerChk = document.getElementById('avail-holding-offer-chk');
    try {
        const resp = await fetch('/api/config/availability', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                status: statusSel ? statusSel.value : 'employed_not_serving',
                last_working_day: lwdInp && lwdInp.value ? lwdInp.value : null,
                base_notice_days: baseInp ? Number(baseInp.value || 60) : 60,
                holding_offer: Boolean(offerChk && offerChk.checked),
                reset: false
            })
        });
        const data = await resp.json();
        if (!resp.ok) {
            showToast(`Error: ${data.detail || 'Invalid availability payload'}`, 'reject');
            return;
        }
        await fetchSniperConfig();
        closeAvailabilityModal();
        showToast(`Availability updated: ${data.availability?.notice_text || 'Saved'}`, 'success');
    } catch (e) {
        showToast(`Failed to save availability: ${e.message}`, 'reject');
    }
}

async function resetAvailabilityOverride() {
    try {
        const resp = await fetch('/api/config/availability', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ reset: true })
        });
        if (resp.ok) {
            await fetchSniperConfig();
            closeAvailabilityModal();
            showToast('Availability reset to config.yaml defaults', 'success');
        } else {
            const errData = await resp.json().catch(() => ({}));
            showToast(`Reset failed: ${errData.detail || resp.status}`, 'reject');
        }
    } catch (e) {
        showToast(`Reset failed: ${e.message}`, 'reject');
    }
}

// --- Unified 5-System Health Monitor & Interview DND Controls ---
let cachedSystemHealth = null;

function escapeHealthHtml(raw) {
    return String(raw ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function renderSystemHealthPill(data) {
    const pill = document.getElementById('system-health-pill');
    const label = document.getElementById('system-health-label');
    if (!pill || !label || !data) return;

    pill.classList.remove('health-loading', 'health-healthy', 'health-warn', 'health-alert', 'health-dnd');
    const dndOn = Boolean(data.interview_dnd?.enabled);
    const overall = String(data.overall_status || 'WARN').toUpperCase();
    const hCnt = data.healthy_count ?? 0;
    const total = data.total_subsystems ?? 5;

    if (dndOn) {
        pill.classList.add('health-dnd');
        label.innerText = `🎙️ DND · ${hCnt}/${total}`;
    } else if (overall === 'ALERT') {
        pill.classList.add('health-alert');
        label.innerText = `System ALERT · ${hCnt}/${total}`;
    } else if (overall === 'HEALTHY') {
        pill.classList.add('health-healthy');
        label.innerText = `System ${hCnt}/${total}`;
    } else {
        pill.classList.add('health-warn');
        label.innerText = `System ${hCnt}/${total}`;
    }
}

function renderSystemHealthModal(data) {
    if (!data) return;
    const subtitle = document.getElementById('health-modal-subtitle');
    const dndBar = document.getElementById('health-dnd-bar');
    const dndTitle = document.getElementById('health-dnd-title');
    const dndDesc = document.getElementById('health-dnd-desc');
    const dndBtn = document.getElementById('btn-toggle-interview-dnd');
    const subList = document.getElementById('health-subsystems-list');
    const latestBanner = document.getElementById('health-latest-run-banner');
    const parkedList = document.getElementById('health-parked-list');

    const res = data.resources || {};
    if (subtitle) {
        const ramTxt = res.available_ram_mb != null ? `${Math.round(res.available_ram_mb)} MB free` : 'n/a';
        subtitle.innerText = `Updated ${data.generated_at_utc || ''} · Chrome ${res.dedicated_chrome_rss_mb ?? 0} MB (${res.cdp_tab_count ?? 0} tab) · macOS RAM ${ramTxt}`;
    }

    const dnd = data.interview_dnd || {};
    const dndOn = Boolean(dnd.enabled);
    if (dndBar) dndBar.classList.toggle('dnd-active', dndOn);
    if (dndTitle) {
        dndTitle.innerText = dndOn ? '🎙️ Interview Focus Shield: ON (Autopilot Paused)' : '🎙️ Interview Focus Shield: OFF';
    }
    if (dndDesc) {
        dndDesc.innerText = dndOn
            ? `Paused (${dnd.reason || 'Interview / Prep focus mode'}). Scheduled runs will log SKIPPED without opening Chrome.`
            : 'Autopilot runs 2x/day (08:45 & 18:45 IST) and auto-skips if Zoom is active or RAM < 1.5 GB.';
    }
    if (dndBtn) {
        dndBtn.innerText = dndOn ? '▶️ Resume Autopilot' : '🎙️ Pause (Interview DND)';
        dndBtn.className = dndOn ? 'btn btn-success-sm' : 'btn btn-warning-sm';
    }

    if (subList) {
        const items = data.subsystems || [];
        subList.innerHTML = items.map(s => {
            const st = String(s.status || 'WARN').toUpperCase();
            const cls = st === 'HEALTHY' ? 'chip-healthy' : (st === 'ALERT' ? 'chip-alert' : 'chip-warn');
            return `
                <div class="health-subsystem-row">
                    <div class="health-subsystem-main">
                        <span class="health-status-chip ${cls}">${escapeHealthHtml(st)}</span>
                        <strong>${escapeHealthHtml(s.name)}</strong>
                    </div>
                    <div class="health-subsystem-detail">${escapeHealthHtml(s.detail)}</div>
                </div>
            `;
        }).join('');
    }

    const ap = data.autopilot || {};
    const td = ap.today || {};
    const yd = ap.yesterday || {};
    const setTxt = (id, val) => {
        const el = document.getElementById(id);
        if (el) el.innerText = val;
    };
    setTxt('health-kpi-applied', `${td.verified_db_applied ?? td.applied ?? 0} / ${yd.verified_db_applied ?? yd.applied ?? 0}`);
    setTxt('health-kpi-pruned', `${td.pruned ?? 0} / ${yd.pruned ?? 0}`);
    setTxt('health-kpi-refheld', `${td.referral_held ?? 0} / ${yd.referral_held ?? 0}`);
    setTxt('health-kpi-captcha', `${td.captcha_parked ?? 0} / ${yd.captcha_parked ?? 0}`);

    if (latestBanner) {
        const lr = ap.latest_run;
        if (lr) {
            latestBanner.innerText = `Latest Run: ${lr.run_id} [${lr.status}] · ${lr.age_hours ?? 0}h ago · `
                + `Applied ${lr.applied_count}, Pruned ${lr.pruned_count}, Held ${lr.referral_held_count}, Parked ${lr.captcha_parked_count}`
                + (lr.notes ? ` · ${lr.notes}` : '');
        } else {
            latestBanner.innerText = ap.verdict_reason || 'No autopilot runs recorded yet (enable daily-job-autopilot automation to start).';
        }
    }

    if (parkedList) {
        const parked = ap.parked_items || [];
        if (!parked.length) {
            parkedList.innerHTML = '<div class="health-parked-empty">✅ All clear — zero parked CAPTCHA tabs.</div>';
        } else {
            parkedList.innerHTML = parked.map(item => {
                const rawUrl = String(item.url || '');
                const safeHref = /^https?:\/\//i.test(rawUrl) ? escapeHealthHtml(rawUrl) : '#';
                return `
                    <div class="health-parked-item">
                        <div>
                            <strong>${escapeHealthHtml(item.company || 'Unknown')}</strong> — ${escapeHealthHtml(item.title || item.job_id || '')}
                            <span class="health-parked-reason">(${escapeHealthHtml(item.reason || 'CAPTCHA')})</span>
                        </div>
                        ${safeHref !== '#' ? `<a href="${safeHref}" target="_blank" rel="noopener noreferrer" class="btn btn-secondary-sm">Open ↗</a>` : ''}
                    </div>
                `;
            }).join('');
        }
    }
}

async function fetchSystemHealth(showFeedback = false) {
    try {
        const resp = await fetch('/api/system/health');
        if (!resp.ok) return null;
        const data = await resp.json();
        cachedSystemHealth = data;
        renderSystemHealthPill(data);
        const modal = document.getElementById('system-health-modal');
        if (modal && !modal.classList.contains('hidden')) {
            renderSystemHealthModal(data);
        }
        if (showFeedback) {
            showToast(`System telemetry refreshed (${data.healthy_count}/${data.total_subsystems} healthy)`, 'success');
        }
        return data;
    } catch (e) {
        if (showFeedback) {
            showToast(`Failed to refresh telemetry: ${e.message}`, 'reject');
        }
        return null;
    }
}

async function openSystemHealthModal() {
    const modal = document.getElementById('system-health-modal');
    if (!modal) return;
    modal.classList.remove('hidden');
    const data = await fetchSystemHealth(false);
    if (data) renderSystemHealthModal(data);
}

function closeSystemHealthModal() {
    const modal = document.getElementById('system-health-modal');
    if (modal) modal.classList.add('hidden');
}

function handleSystemHealthOverlayClick(event) {
    if (event.target && event.target.id === 'system-health-modal') {
        closeSystemHealthModal();
    }
}

async function toggleInterviewDndFromModal() {
    const currentlyOn = Boolean(cachedSystemHealth?.interview_dnd?.enabled);
    const nextEnabled = !currentlyOn;
    try {
        const resp = await fetch('/api/system/interview-dnd', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                enabled: nextEnabled,
                reason: nextEnabled ? 'Interview / Prep focus mode (Command Center toggle)' : ''
            })
        });
        if (!resp.ok) {
            const errData = await resp.json().catch(() => ({}));
            showToast(`DND update failed: ${errData.detail || resp.status}`, 'reject');
            return;
        }
        const refreshed = await fetchSystemHealth(false);
        if (refreshed) renderSystemHealthModal(refreshed);
        showToast(
            nextEnabled ? '🎙️ Interview DND enabled — autopilot paused cleanly' : '▶️ Interview DND disabled — autopilot active',
            'success'
        );
    } catch (e) {
        showToast(`DND toggle failed: ${e.message}`, 'reject');
    }
}


