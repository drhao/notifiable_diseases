import json
import os
import re
import logging
from datetime import datetime

from dashboard_common import SECURITY_JS, embed_json

logger = logging.getLogger(__name__)

HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-TW">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Taiwan Notifiable Diseases Dashboard</title>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&family=Noto+Sans+TC:wght@300;400;500;700&display=swap" rel="stylesheet">
    <link rel="alternate" type="application/rss+xml" title="法定傳染病更新 RSS" href="feed.xml">
    <style>
        :root {
            --bg-color: #ffffff;
            --text-primary: #111111;
            --text-secondary: #737373;
            --border-color: #e5e5e5;
            --table-header-color: #525252;
            --row-hover: #fafafa;
            --accent-color: #000000;
            --tag-bg: #f5f5f5;
            --nav-bg: rgba(255, 255, 255, 0.9);
        }

        * { margin: 0; padding: 0; box-sizing: border-box; outline: none; }

        body {
            font-family: 'Inter', 'Noto Sans TC', sans-serif;
            background-color: var(--bg-color);
            color: var(--text-primary);
            padding: 2rem;
            min-height: 100vh;
            display: flex;
            flex-direction: column;
        }

        /* Sticky Header with Nav */
        header {
            position: sticky;
            top: 0;
            z-index: 100;
            background: var(--nav-bg);
            backdrop-filter: blur(8px);
            padding-bottom: 1rem;
            border-bottom: 1px solid var(--border-color);
            margin-bottom: 1rem;
        }

        .header-top {
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 1rem;
            padding-top: 1rem;
        }

        h1 { font-size: 1.25rem; font-weight: 600; }

        #searchInput {
            padding: 0.5rem 1rem;
            border: 1px solid var(--border-color);
            border-radius: 6px;
            font-size: 0.9rem;
            width: 240px;
        }

        /* Category Nav */
        .category-nav {
            display: flex;
            gap: 0.5rem;
            overflow-x: auto;
            padding-bottom: 0.5rem;
        }
        
        .nav-btn {
            background: #fff;
            border: 1px solid var(--border-color);
            padding: 0.4rem 0.8rem;
            border-radius: 99px;
            font-size: 0.8rem;
            cursor: pointer;
            white-space: nowrap;
            transition: all 0.2s;
            color: var(--text-secondary);
        }
        
        .nav-btn:hover {
            border-color: #000;
            color: #000;
        }
        
        .nav-btn.active {
            background: #000;
            color: #fff;
            border-color: #000;
        }

        /* Table */
        .table-container {
            flex: 1;
            min-width: 0; /* let this flex item shrink so the wide table scrolls
                             inside it instead of stretching the whole page */
            overflow: auto;
            border: 1px solid var(--border-color);
            border-radius: 8px;
            background: #fff;
            -webkit-overflow-scrolling: touch;
        }

        table {
            width: 100%;
            border-collapse: separate;
            border-spacing: 0;
            min-width: 1600px;
        }
        
        thead {
            position: sticky;
            top: 0;
            z-index: 20;
            background: #f9f9f9;
        }
        
        th {
            text-align: left;
            font-weight: 600;
            color: var(--table-header-color);
            padding: 0.75rem 1rem;
            border-bottom: 1px solid var(--border-color);
            background: #f9f9f9;
            font-size: 0.85rem;
            white-space: nowrap;
        }

        td {
            padding: 1rem;
            border-bottom: 1px solid var(--border-color);
            vertical-align: top;
            font-size: 0.9rem;
            color: #333;
            line-height: 1.6;
        }

        /* Essential for Line Breaks */
        .cell-content {
            white-space: pre-wrap; /* Preserves extract newlines */
            max-height: 200px;
            overflow: hidden;
            position: relative;
        }
        
        .subtype {
            font-weight: 600;
            margin: 10px 0 4px;
            padding-top: 6px;
            border-top: 1px solid #e5e7eb;
        }
        /* Sampling table, shown in a dialog (resets the main table's rules) */
        #samplingDialog { margin: auto; width: min(1200px, 94vw); max-height: 88vh; padding: 0; border: 1px solid var(--border-color); border-radius: 8px; }
        #samplingDialog .dialog-head { position: sticky; top: 0; z-index: 2; display: flex; justify-content: space-between; align-items: center; gap: 1rem; padding: 0.75rem 1rem; background: #fff; border-bottom: 1px solid var(--border-color); }
        #samplingDialog .dialog-body { padding: 1rem; overflow-x: auto; }
        .sampling-table { min-width: 900px; border-collapse: collapse; margin-bottom: 1rem; }
        .sampling-table thead { position: static; }
        .sampling-table th, .sampling-table td,
        .sampling-table th:first-child, .sampling-table td:first-child {
            position: static; width: auto; min-width: 4.5em; padding: 0.5rem 0.6rem; border: 1px solid var(--border-color);
            font-size: 0.82rem; white-space: pre-line; vertical-align: top;
        }
        .sampling-btn { display: block; margin-top: 0.5rem; padding: 0.3rem 0.6rem; font-size: 0.8rem; background: #fff; border: 1px solid var(--border-color); border-radius: 6px; cursor: pointer; }
        .cell-content.expanded {
            max-height: none;
        }

        /* Sticky First Column */
        th:first-child, td:first-child {
            position: sticky;
            left: 0;
            background: #fff;
            z-index: 10;
            width: 220px;
            min-width: 220px;
            border-right: 1px solid var(--border-color);
        }
        thead th:first-child {
            z-index: 30;
            background: #f9f9f9;
        }

        @media (max-width: 768px) {
            body {
                padding: 1rem;
                overflow-x: hidden; /* only the table scrolls sideways, not the page */
            }
            h1 { font-size: 1.1rem; }
            th, td { padding: 0.6rem; font-size: 0.85rem; }
            .cell-content { max-height: 140px; }
            th:first-child, td:first-child {
                width: 130px;
                min-width: 130px;
            }
            .header-top {
                flex-direction: column;
                align-items: flex-start;
                gap: 0.5rem;
            }
            #searchInput {
                width: 100%;
            }
        }

        /* Ensure scrolling lands correctly below header */
        .category-header-row {
            scroll-margin-top: 180px;
        }

        .category-header-row td {
            background: #f1f1f1;
            font-weight: 700;
            color: #000;
            padding: 0.75rem 1rem;
            font-size: 1rem;
            border-top: 2px solid #e5e5e5;
        }

        /* Nav Buttons */
        .nav-btn {
            background: #fff;
            border: 1px solid #e5e5e5;
            padding: 0.5rem 1rem;
            border-radius: 6px; /* slightly more square for better touch */
            font-size: 0.85rem;
            font-weight: 500;
            cursor: pointer;
            white-space: nowrap;
            transition: all 0.2s;
            color: #333;
            box-shadow: 0 1px 2px rgba(0,0,0,0.05);
        }
        
        .nav-btn:hover {
            border-color: #000;
            color: #000;
            background: #fafafa;
            transform: translateY(-1px);
        }

        .toggle-btn {
            background: none;
            border: none;
            color: var(--text-secondary);
            cursor: pointer;
            font-size: 0.8rem;
            margin-top: 0.5rem;
            padding: 0;
            text-decoration: underline;
            display: none;
        }
        
        .tag {
            display: inline-block;
            font-size: 0.7rem;
            padding: 2px 6px;
            background: var(--tag-bg);
            border-radius: 4px;
            color: var(--text-secondary);
            margin-left: 8px;
            border: 1px solid var(--border-color);
            vertical-align: middle;
        }
        
        .badge-update {
            display: inline-block;
            font-size: 0.7rem;
            padding: 2px 6px;
            background: #fef08a; /* yellow-200 */
            color: #854d0e; /* yellow-800 */
            border: 1px solid #fde047; /* yellow-300 */
            border-radius: 4px;
            margin-left: 6px;
            font-weight: 500;
            vertical-align: middle;
        }
        
        .pdf-link {
            font-size: 0.75rem;
            color: #000;
            text-decoration: none;
            opacity: 0.5;
            display: block;
            margin-top: 6px;
        }
        .pdf-link:hover { opacity: 1; text-decoration: underline; }

        /* Modal */
        .modal-overlay {
            position: fixed; top: 0; left: 0; width: 100%; height: 100%;
            background: rgba(0,0,0,0.5); z-index: 1000;
            display: none; justify-content: center; align-items: center;
        }
        .modal {
            background: #fff; padding: 2rem; border-radius: 12px;
            max-width: 600px; width: 90%; max-height: 90vh; overflow-y: auto;
            box-shadow: 0 4px 20px rgba(0,0,0,0.15);
        }
        .modal h2 { margin-bottom: 1rem; color: var(--text-primary); }
        .modal p, .modal ul { margin-bottom: 1rem; color: #444; line-height: 1.6; }
        .modal ul { list-style: disc; padding-left: 1.5rem; }
        .close-modal {
            float: right; cursor: pointer; font-size: 1.8rem; line-height: 0.8; color: #888;
        }
        .close-modal:hover { color: #000; }
    </style>
</head>
<body>

    <header>
        <div class="header-top">
            <div>
                <h1>台灣法定傳染病病例定義總覽 | Taiwan Notifiable Disease Case Definitions</h1>
                <div style="font-size:0.8rem; color:#666; font-weight:400; margin-top:4px">最後更新： <!-- LAST_UPDATED --></div>
            </div>
            <div style="display:flex; gap:1rem; align-items:center; flex-wrap:wrap;">
                <a href="manuals.html" class="nav-btn primary" style="background: #000; color: #fff; text-decoration: none;">📄 防治工作手冊 (Manuals)</a>
                <button onclick="openModal()" class="nav-btn">關於 / About</button>
                <select id="sortSelect" style="padding:0.5rem; border-radius:6px; border:1px solid #e5e5e5; font-size:0.9rem">
                    <option value="category">Sort by Category</option>
                    <option value="name">Sort by English Name</option>
                </select>
                <input type="text" id="searchInput" placeholder="Search diseases...">
            </div>
        </div>
        <div class="category-nav" id="catNav">
            <!-- Buttons injected by JS -->
        </div>
    </header>

    <div id="recentUpdatesBanner" style="display:none; padding: 0.8rem 1rem; margin-bottom: 1rem; background: #fffbeb; border: 1px solid #fde047; border-radius: 8px; font-size: 0.9rem; color: #854d0e; line-height: 1.5;"></div>

    <div class="table-container" id="tableContainer">
        <table id="mainTable">
            <thead>
                <tr>
                    <th>Disease Name</th>
                    <th>Clinical Criteria <br><span style="opacity:0.6; font-weight:400">臨床條件</span></th>
                    <th>Lab Criteria <br><span style="opacity:0.6; font-weight:400">檢驗條件</span></th>
                    <th>Epidemiology Criteria<br><span style="opacity:0.6; font-weight:400">流行病學條件</span></th>
                    <th>Reporting Criteria<br><span style="opacity:0.6; font-weight:400">通報定義</span></th>
                    <th>Case Classification <br><span style="opacity:0.6; font-weight:400">疾病分類</span></th>
                    <th>Specimen Sampling<br><span style="opacity:0.6; font-weight:400">檢體採檢送驗事項</span></th>
                </tr>
            </thead>
            <tbody id="tableBody">
                <!-- Rows -->
            </tbody>
        </table>
    </div>

    <dialog id="samplingDialog" aria-labelledby="samplingTitle">
        <div class="dialog-head">
            <strong id="samplingTitle"></strong>
            <form method="dialog"><button class="nav-btn">關閉</button></form>
        </div>
        <div class="dialog-body" id="samplingBody"></div>
    </dialog>

    <!-- About Modal -->
    <div id="aboutModal" class="modal-overlay">
        <div class="modal">
            <span class="close-modal" onclick="closeModal()">&times;</span>
            <h2>關於本儀表板 (About)</h2>
            <p>
                本儀表板旨在提供一個清晰、易於檢索的介面，彙整台灣衛生福利部疾病管制署 (Taiwan CDC) 公告之法定傳染病定義。
                所有資料皆由官方 PDF 文件經自動化程式解析後呈現，方便醫療人員與研究者快速查閱。
            </p>
            <h3>主要功能：</h3>
            <ul>
                 <li><b>快速搜尋 (Search)：</b> 支援中英文病名及內容關鍵字即時篩選。</li>
                 <li><b>分類瀏覽 (Sort)：</b> 可依照法定傳染病分類（第一類至第五類）或英文病名排序。</li>
                 <li><b>詳細內容 (Details)：</b> 點擊「Show More」可展開完整的臨床條件、通報定義等詳細規範。</li>
                 <li><b>原始文件 (PDF)：</b> 點擊連結可直接下載或閱覽 CDC 原始 PDF 檔案。</li>
                 <li><b>病例分類 (Classification)：</b> 自動標示並以顏色區分「可能病例 (Suspected)」、「極可能病例 (Probable)」與「確定病例 (Confirmed)」。</li>
                 <li><b>自動追蹤更新 (Auto-Update)：</b> 系統自動監控官網發布之最新 PDF，於 30 日內有異動時以 <span class="badge-update" style="margin:0 4px; pointer-events:none;">✨ 剛更新</span> 提示。</li>
                 <li><b>文字差異高亮 (Text Diff)：</b> 自動比對新舊版文件，刪除文字以<del>灰色刪除線</del>標示，新增文字以<b style="color: #ea580c; background: #ffedd5;">亮橘色粗體</b>高亮顯示。</li>
            </ul>
             <br>
             <p style="font-size:0.9rem; color:#888; border-top:1px solid #eee; padding-top:1rem">
                資料來源：台灣衛生福利部疾病管制署 (Taiwan CDC)。<br>
                本專案為資訊整合工具，非官方網站，內容僅供參考，實際規範請以 CDC 公告為準。<br>
                系統最後更新時間： <!-- LAST_UPDATED -->
             </p>
        </div>
    </div>

    <script>
        const DATA = __DATA_PLACEHOLDER__;

__SECURITY_JS__

        const tbody = document.getElementById('tableBody');
        const catNav = document.getElementById('catNav');
        const searchInput = document.getElementById('searchInput');
        const sortSelect = document.getElementById('sortSelect');
        
        // Initial Sort State
        let currentSort = 'category'; 

        const COLS = ["臨床條件", "檢驗條件", "流行病學條件", "通報定義", "疾病分類", "檢體採檢送驗事項"];

        // Group categories for navigation
        // Key map for sorting/labels
        const CAT_ORDER = [1, 5, 2, 3, 4, 99];
        const CAT_LABELS = {
            1: "Cat 1 第一類",
            2: "Cat 2 第二類",
            3: "Cat 3 第三類",
            4: "Cat 4 第四類",
            5: "Cat 5 第五類",
            99: "Other 其他"
        };
        
        // Find Recently Updated (last 30 days)
        const THIRTY_DAYS_MS = 30 * 24 * 60 * 60 * 1000;
        const now = Date.now();
        const recentUpdates = [];
        const recentUpdateSet = new Set();
        
        DATA.forEach(d => {
            if (d.last_pdf_update) {
                const updateTime = new Date(d.last_pdf_update).getTime();
                if (now - updateTime <= THIRTY_DAYS_MS) {
                    recentUpdates.push(d);
                    recentUpdateSet.add(d.name);
                }
            }
        });
        
        const banner = document.getElementById('recentUpdatesBanner');
        if (recentUpdates.length > 0) {
            banner.style.display = 'block';
            let html = `<strong>✨ 剛更新 (最近30天內):</strong> `;
            const links = recentUpdates.map(d => `<a href="#" data-name="${esc(d.name)}" onclick="searchInput.value=this.dataset.name; render(searchInput.value); return false;" style="color:#a16207; font-weight:500; text-decoration:none;">${esc(d.name)}</a>`);
            html += links.join("、");
            banner.innerHTML = html;
        }

        // --- 檢體採檢送驗事項 ---
        function samplingSummary(d) {
            const lines = [];
            (d.sampling_tables || []).slice(0, 1).forEach(t => {
                // 採檢項目 is the specimen, unless the template has a 檢體種類 column
                const kind = t.columns.findIndex(c => /^(檢體|採檢)種類/.test(c));
                const specimen = kind >= 0 ? kind : t.columns.findIndex(c => c === '採檢項目');
                const timing = t.columns.findIndex(c => /^採檢時/.test(c));
                t.rows.forEach(r => {
                    const when = timing >= 0 ? r[timing] : '';
                    const line = `<div style="margin-bottom:6px"><strong>${esc(r[specimen])}</strong>${when ? `<br>${esc(when)}` : ''}</div>`;
                    if (!lines.includes(line)) lines.push(line);
                });
            });
            if (!lines.length) {
                // No table: most of these just refer to the sampling manual
                const text = d.sampling_tables ? d["檢體採檢送驗事項"] : '';
                return text ? `<div class="cell-content" style="min-width:180px; overflow-wrap:anywhere">${esc(text)}</div>` : '';
            }
            return `<div class="cell-content" style="min-width:180px">${lines.join('')}</div>
                <button class="toggle-btn" onclick="toggle(this)" style="display:none">Show More</button>
                <button class="sampling-btn" data-name="${esc(d.name)}" onclick="showSampling(this.dataset.name)">完整採檢表</button>`;
        }

        // Rows repeat merged cells; merge equal neighbours again for reading.
        function samplingTable(t) {
            let html = `<table class="sampling-table"><thead><tr>${t.columns.map(c => `<th>${esc(c)}</th>`).join('')}</tr></thead><tbody>`;
            t.rows.forEach((row, i) => {
                html += '<tr>';
                row.forEach((cell, j) => {
                    if (i > 0 && t.rows[i - 1][j] === cell) return;
                    let span = 1;
                    while (i + span < t.rows.length && t.rows[i + span][j] === cell) span++;
                    html += `<td rowspan="${span}">${esc(cell)}</td>`;
                });
                html += '</tr>';
            });
            return html + '</tbody></table>';
        }

        function showSampling(name) {
            const d = DATA.find(x => x.name === name);
            document.getElementById('samplingTitle').textContent = `${name}　檢體採檢送驗事項`;
            document.getElementById('samplingBody').innerHTML = d.sampling_tables.map(samplingTable).join('');
            document.getElementById('samplingDialog').showModal();
        }

        function render(filter = '') {
            tbody.innerHTML = '';
            catNav.innerHTML = '';
            
            const f = filter.toLowerCase();
            let filtered = DATA.filter(d => 
                d.name.toLowerCase().includes(f) || 
                (d.english_name && d.english_name.toLowerCase().includes(f)) ||
                (d.content && d.content.toLowerCase().includes(f))
            );
            
            // Apply Sorting
            if (currentSort === 'name') {
                // Sort by English Name -> Chinese Name
                filtered.sort((a, b) => {
                    const enA = (a.english_name || a.name).toLowerCase();
                    const enB = (b.english_name || b.name).toLowerCase();
                    return enA.localeCompare(enB);
                });
                
                // Hide Category Nav when sorting by name
                catNav.style.display = 'none';
                
            } else {
                // Sort by Category Sort Key (which is already done in Python, but we can ensure it here)
                // Actually DATA comes sorted by category key from Python.
                // We just need to ensure we process them in order for grouping separators.
                
                 catNav.style.display = 'flex';
            }

            let lastCat = null;
            const catsFound = new Set();
            
            filtered.forEach((d, index) => {
                const currentCat = d.sort_key || 99;
                catsFound.add(currentCat);
                
                // Add Category Header Row if we are in Category Sort Mode
                if (currentSort === 'category' && currentCat !== lastCat) {
                    lastCat = currentCat;
                    
                    // Row for anchor
                    const headerRow = document.createElement('tr');
                    headerRow.className = 'category-header-row';
                    headerRow.id = `cat-${currentCat}`;
                    headerRow.innerHTML = `<td colspan="7">${CAT_LABELS[currentCat] || "Other"}</td>`;
                    tbody.appendChild(headerRow);
                }

                const tr = document.createElement('tr');
                
                const isUpdated = recentUpdateSet.has(d.name);
                const updatedBadgeHtml = isUpdated ? `<span class="badge-update">✨ 剛更新</span>` : '';
                
                // Name Col with tag inline + English Name
                let html = `<td>
                    <div><span style="font-weight:600">${esc(d.name)}</span>${d.category_tag ? `<span class="tag">${esc(d.category_tag)}</span>` : ''}${updatedBadgeHtml}</div>
                    ${d.english_name ? `<div style="font-size:0.8rem; color:#555; margin-top:2px">${esc(d.english_name)}</div>` : ''}
                    ${d.revision_date ? `<div style="font-size:0.75rem; color:#777; margin-top:2px">文件修訂 ${esc(d.revision_date)}</div>` : ''}
                    <a href="${esc(safeUrl(d.url))}" target="_blank" class="pdf-link">View PDF</a>
                </td>`;
                
                COLS.forEach(key => {
                    // Specimens and timing here; the full table opens in a dialog
                    if (key === "檢體採檢送驗事項") {
                        html += `<td>${samplingSummary(d)}
                            <a href="${esc(safeUrl(d.url))}" target="_blank" class="pdf-link" style="opacity:1">詳見 PDF</a>
                        </td>`;
                    } else if (key === "疾病分類" && (d.suspected_case || d.probable_case || d.confirmed_case)) {
                        // Render structured case definitions
                        html += `<td><div class="cell-content">`;
                        
                        const printCase = (caseRaw, caseDiff) => {
                            if (!caseRaw) return '';
                            return (isUpdated && caseDiff) ? renderDiff(caseDiff) : esc(caseRaw);
                        };
                        
                        // Text before the first class, e.g. 由防疫醫師審查判定.
                        if (d.classification_note) {
                            html += `<div style="margin-bottom:8px; color:#555">${esc(d.classification_note)}</div>`;
                        }

                        // Several subtypes: show each with its own classes, unless
                        // there is a recent diff to show on the (labelled) flat fields.
                        const classes = d.case_classification || [];
                        const hasDiff = isUpdated && (d.suspected_case_diff || d.probable_case_diff || d.confirmed_case_diff);
                        const bySubtype = classes.length > 1 && !hasDiff;
                        if (bySubtype) {
                            const CLASS_LABELS = [
                                ['suspected_case', '可能病例 Suspected', '#eab308'],
                                ['probable_case', '極可能病例 Probable', '#f97316'],
                                ['confirmed_case', '確定病例 Confirmed', '#ef4444']];
                            classes.forEach(c => {
                                html += `<div class="subtype">${esc(c.subtype)}</div>`;
                                CLASS_LABELS.forEach(([k, label, color]) => {
                                    if (c[k]) html += `<div style="margin-bottom:8px"><strong style="color:${color}; font-size:0.85em">${label}</strong><br>${esc(c[k])}</div>`;
                                });
                            });
                        }

                        if (!bySubtype && d.suspected_case) {
                            html += `<div style="margin-bottom:8px"><strong style="color:#eab308; font-size:0.85em">可能病例 Suspected</strong><br>${printCase(d.suspected_case, d.suspected_case_diff)}</div>`;
                        }
                        if (!bySubtype && d.probable_case) {
                            html += `<div style="margin-bottom:8px"><strong style="color:#f97316; font-size:0.85em">極可能病例 Probable</strong><br>${printCase(d.probable_case, d.probable_case_diff)}</div>`;
                        }
                        if (!bySubtype && d.confirmed_case) {
                            html += `<div><strong style="color:#ef4444; font-size:0.85em">確定病例 Confirmed</strong><br>${printCase(d.confirmed_case, d.confirmed_case_diff)}</div>`;
                        }
                        
                        html += `</div>
                        <button class="toggle-btn" onclick="toggle(this)" style="display:none">Show More</button>
                        </td>`;
                    } else {
                        const text = (isUpdated && d[key + "_diff"]) ? renderDiff(d[key + "_diff"]) : esc(d[key] || "");
                        html += `<td>
                            <div class="cell-content">${text}</div>
                            ${text ? '<button class="toggle-btn" onclick="toggle(this)" style="display:none">Show More</button>' : ''}
                        </td>`;
                    }
                });
                
                tr.innerHTML = html;
                tbody.appendChild(tr);
            });
            
            // Generate Nav Buttons
            CAT_ORDER.forEach(c => {
                if (catsFound.has(c)) {
                    const btn = document.createElement('button');
                    btn.className = 'nav-btn';
                    btn.textContent = CAT_LABELS[c];
                    btn.onclick = () => {
                        const el = document.getElementById(`cat-${c}`);
                        if(el) {
                            el.scrollIntoView({ behavior: 'smooth', block: 'start' });
                        }
                    };
                    catNav.appendChild(btn);
                }
            });
            
            // Helper to check overflow
            setTimeout(() => {
                document.querySelectorAll('.cell-content').forEach(div => {
                    if (div.scrollHeight > div.clientHeight) {
                         const btn = div.nextElementSibling;
                         if (btn && btn.classList.contains('toggle-btn')) {
                             btn.style.display = 'inline-block';
                         }
                    }
                });
            }, 0);
        }

        window.toggle = function(btn) {
            const div = btn.previousElementSibling;
            div.classList.toggle('expanded');
            btn.textContent = div.classList.contains('expanded') ? 'Show Less' : 'Show More';
        }

        // Modal Functions
        window.openModal = function() {
            document.getElementById('aboutModal').style.display = 'flex';
        }
        window.closeModal = function() {
            document.getElementById('aboutModal').style.display = 'none';
        }
        // Close modal when clicking outside
        window.onclick = function(event) {
            const modal = document.getElementById('aboutModal');
            if (event.target == modal) {
                modal.style.display = "none";
            }
        }

        searchInput.addEventListener('input', e => render(e.target.value));
        sortSelect.addEventListener('change', (e) => {
            currentSort = e.target.value;
            render(searchInput.value);
        });

        render();
    </script>
</body>
</html>
"""

def parse_source_category(source_cat):
    """Convert source_category string to sort key."""
    if not source_cat:
        return 99
    cn_map = {'一': 1, '二': 2, '三': 3, '四': 4, '五': 5}
    match = re.search(r'第([一二三四五0-9]+)類', source_cat)
    if match:
        val_str = match.group(1)
        val = cn_map.get(val_str)
        if val:
            return val
        if val_str.isdigit():
            return int(val_str)
    return 99

def parse_category_sort_key(classification):
    if not classification: return 99, ""
    match = re.search(r'第([一二三四五0-9]+)類', classification)
    if match:
        val_str = match.group(1)
        cn_map = {'一': 1, '二': 2, '三': 3, '四': 4, '五': 5}
        val = cn_map.get(val_str)
        if not val and val_str.isdigit(): val = int(val_str)
        if val: return val, f"第{val_str}類"
    return 99, ""

def main():
    from cdc_common import setup_logging
    setup_logging()
    try:
        with open("diseases.json", "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        logger.error("diseases.json not found")
        return

    for d in data:
        # Use source_category from scraper if available, fallback to parsing 疾病分類
        source_cat = d.get('source_category', '')
        if source_cat:
            d['sort_key'] = parse_source_category(source_cat)
            d['category_tag'] = source_cat
        else:
            # Fallback to parsing from content
            sort_key, tag = parse_category_sort_key(d.get("疾病分類", ""))
            d['sort_key'] = sort_key
            d['category_tag'] = tag

    # Sort order: 1, 5, 2, 3, 4, others (99)
    custom_order = {1: 0, 5: 1, 2: 2, 3: 3, 4: 4, 99: 5}
    data.sort(key=lambda x: (custom_order.get(x['sort_key'], 5), x['name']))
    json_str = embed_json(data)
    
    # Determine last updated time
    # Priority: metadata.json > diseases.json mtime > now
    last_updated = datetime.now().strftime("%Y-%m-%d %H:%M")
    
    if os.path.exists("metadata.json"):
        try:
            with open("metadata.json", "r", encoding="utf-8") as f:
                meta = json.load(f)
                last_updated = meta.get("last_updated", last_updated)
        except Exception:
            pass # Fallback
    elif os.path.exists("diseases.json"):
        ts = os.path.getmtime("diseases.json")
        last_updated = datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")

    html_content = HTML_TEMPLATE.replace("__SECURITY_JS__", SECURITY_JS)
    html_content = html_content.replace("__DATA_PLACEHOLDER__", json_str)
    html_content = html_content.replace("<!-- LAST_UPDATED -->", last_updated)
    
    with open("index.html", "w", encoding="utf-8") as f:
        f.write(html_content)

    # Update README.md
    readme_path = "README.md"
    if os.path.exists(readme_path):
        with open(readme_path, "r", encoding="utf-8") as f:
            content = f.read()
        
        # Replace date line (count=1 so we only touch the first occurrence)
        new_content = re.sub(r"\*\*最後更新日期:\*\*.*", f"**最後更新日期:** {last_updated}", content, count=1)
        
        with open(readme_path, "w", encoding="utf-8") as f:
            f.write(new_content)
        logger.info("Updated README.md timestamp.")

    logger.info("Generated index.html with %d diseases. Updated: %s", len(data), last_updated)

if __name__ == "__main__":
    main()
