<template>
  <div v-if="!ready" class="boot-screen"><div class="brand-mark">知</div><p>{{ company ? '连接企业知识库' : '连接项目知识中枢' }}</p><small>{{ error || '正在读取本机资料' }}</small></div>
  <div v-else-if="!signedIn" class="login-screen"><div class="login-orbit" aria-hidden="true"/><form class="login-card" @submit.prevent="login"><div class="brand"><div class="brand-mark">知</div><div>知序<small>KNOWLEDGE STUDIO</small></div></div><h1>让项目的知识<br>持续生长。</h1><p>双击工程中的「打开知识大脑.cmd」可直接进入，或使用原工作台的本地账号。</p><label>本地账号<input v-model="email" autocomplete="username" type="email" required></label><label>密码<input v-model="password" autocomplete="current-password" type="password" required></label><p v-if="error" class="error-text" role="alert">{{ error }}</p><button class="primary" type="submit" :disabled="acting">进入工作台 <Icon name="arrow"/></button><small>本机单用户 · 资料与知识保留在本地工程</small></form></div>
  <main v-else class="studio-shell">
    <aside v-if="!embedded" class="studio-sidebar" :inert="overlayActive">
      <a href="#" class="brand" @click.prevent="tab = 'network'"><span class="brand-mark">知</span><span>知序<small>KNOWLEDGE STUDIO</small></span></a>
      <div class="project-select"><span class="project-monogram">04</span><div>电缆 4.0 项目<small>项目知识空间</small></div><span class="status-light"/></div>
      <div class="nav-caption">工作空间</div>
      <nav class="main-nav" aria-label="工作空间"><button v-for="item in tabs" :key="item.id" :class="{active: tab === item.id}" :aria-label="item.label" :aria-pressed="tab === item.id" :title="item.label" @click="tab = item.id"><Icon :name="item.icon"/><span>{{ item.label }}</span><em v-if="item.id === 'review' && state?.counts.pending">{{ state.counts.pending }}</em><b v-else-if="item.id === 'learning' && running" class="working-dot"/></button></nav>
      <template v-if="tab === 'network' && graph"><div class="nav-caption filter-caption">业务域<button @click="group = 'all'">全部</button></div><div class="domain-list"><button v-for="(color, name) in GROUP_COLORS" :key="name" :class="{active: group === name}" @click="group = group === name ? 'all' : String(name)"><i :style="{background: color}"/><span>{{ name === 'SRM目标功能' ? 'SRM 采购协同' : name }}</span><small>{{ graph.nodes.filter(n => n.kind === 'module' && n.group === name).length }}</small></button></div></template>
      <div class="sidebar-bottom"><div class="schedule-note"><Icon name="clock"/><div>每日沉淀 <strong>09:00</strong><small>电脑与 Codex 运行时执行</small></div></div><div class="local-owner"><span>J</span><div>本机工作空间<small><i class="status-light"/> LOCAL / PRIVATE</small></div><button @click="logout" title="退出本地会话" aria-label="退出本地会话">↗</button></div></div>
    </aside>
    <section class="studio-main" :inert="overlayActive">
      <header class="studio-topbar"><div class="breadcrumb">{{ company ? '企业知识库' : '电缆 4.0' }} <span>/</span><strong>{{ tabs.find(t => t.id === tab)?.label }}</strong></div><div class="topbar-actions"><span class="service-state"><i class="status-light"/>本机已连接</span><button class="icon-button" @click="refresh(true)" aria-label="刷新工作台" :disabled="loading"><Icon name="refresh"/></button><button class="primary small" @click="showUpload = true"><Icon name="upload"/>添加资料</button></div></header>
      <div v-if="error" class="notice error-notice" role="alert">{{ error }}<button @click="error = ''" aria-label="关闭错误提示">×</button></div>
      <template v-if="state">
        <section v-if="state.foundation && tab !== 'chat'" class="source-baseline" aria-label="只读项目来源"><div class="baseline-caption"><i class="status-light"/><strong>四端只读来源</strong><span>旧AI知识已删除</span></div><div v-for="(repo, key) in state.foundation.repositories" :key="key" class="baseline-repo"><strong>{{ repositoryNames[key] || key }}</strong><code :title="repo.head">{{ repo.branch || '分支待核' }}</code><small :class="{amber: repo.dirty}">{{ repo.dirty ? '含本地改动' : '检出基线' }}</small></div></section>
        <section v-if="tab !== 'chat'" class="page-heading"><div><div class="eyebrow">{{ company ? 'KNOWLEDGE LIBRARY' : 'PROJECT INTELLIGENCE' }} <span>持续积累 · 有据可查</span></div><h1>{{ headings[tab][0] }}<span>{{ headings[tab][1] }}</span></h1><p>{{ company ? companyDescriptions[tab] : descriptions[tab] }}</p></div><button v-if="tab !== 'review'" class="quiet-button" @click="start('learn')" :disabled="busy"><Icon :name="running ? 'clock' : 'learn'"/>{{ running ? phaseLabel(running.result.phase) : '学习新增资料' }}<span v-if="!running">↗</span></button><span v-else class="review-count">{{ state.counts.pending }} 条待确认</span></section>
        <section v-if="tab !== 'chat' && tab !== 'topics'" class="metric-strip" aria-label="真实知识覆盖"><div><span>登记资料</span><strong>{{ state.counts.sources }}<small>份</small></strong><em>保留来源与版本</em></div><div><span>已完成正文精读</span><strong>{{ state.counts.covered }}<small>/ {{ state.counts.sources }}</small></strong><div class="mini-progress"><i :style="{width: coverage + '%'}"/></div><em v-if="state.coverage">当前版本已读 {{ state.coverage.read_chars.toLocaleString() }} 字符</em></div><div><span>沉淀为候选知识</span><strong>{{ state.cards.length }}<small>张</small></strong><em>{{ state.counts.accepted }} 张已人工确认</em></div><div><span>需要关注</span><strong class="amber">{{ state.counts.pending + state.counts.stale }}<small>项</small></strong><em>{{ state.counts.conflicts }} 项候选差异 · {{ state.counts.stale }} 项过期</em></div></section>

        <section v-if="tab === 'learning' && state.coverage" class="reading-overview" aria-label="各端正文精读进度"><div class="reading-overview-caption"><strong>{{ company ? '资料精读进度' : '各端实际进度' }}</strong><span>尚余约 {{ state.coverage.remaining_units.toLocaleString() }} 个片段 · 引文校验成功后推进</span></div><div class="reading-lanes"><div v-for="(item, key) in state.coverage.repositories" :key="key"><strong>{{ repositoryNames[key] || scopes[key] || key }}</strong><span>{{ item.covered }} / {{ item.sources }} 份完成 · {{ item.partial }} 份部分已读</span><i><b :style="{width: (item.read_chars / Math.max(1, item.total_chars) * 100) + '%'}"/></i><small>{{ (item.read_chars / Math.max(1, item.total_chars) * 100).toFixed(2) }}% 正文字符</small></div></div></section>

        <ChatPanel v-if="tab === 'chat'" :counts="state.counts" @source="citation => openSource(citation.source_id, citation.revision, citation.offset)" @upload="showUpload = true" @unauthorized="signedIn = false"/>
        <TopicsPanel v-else-if="tab === 'topics'" @source="citation => openSource(citation.source_id, citation.revision, citation.offset)" @unauthorized="signedIn = false"/>
        <section v-else-if="tab === 'network'" class="network-workspace">
          <div class="network-main"><div class="network-toolbar"><div class="search-field"><Icon name="search"/><input v-model="query" :placeholder="company ? '搜索资料或知识…' : '搜索模块、需求、代码或知识…'" aria-label="搜索知识节点"><button v-if="query" @click="query = ''" aria-label="清空搜索">×</button><kbd v-else>/</kbd></div><select v-if="embedded && !company" v-model="group" aria-label="筛选业务域"><option value="all">全部业务域</option><option v-for="(_, name) in GROUP_COLORS" :key="name" :value="name">{{ name }}</option></select><select v-model="layer" aria-label="筛选知识层级"><option value="all">所有知识层级</option><option v-if="!company" value="module">业务模块</option><option v-if="!company" value="function">功能条目</option><option value="document">来源文档</option><option value="card">沉淀知识</option><option v-if="!company" value="code">代码与表名</option></select></div>
            <div v-if="query" class="network-search-results"><button v-for="node in matches.slice(0, 8)" :key="node.id" @click="choose(node.id)"><i :style="{background: colorFor(node)}"/><span>{{ node.label }}</span><small>{{ KIND_LABELS[node.kind] }}</small></button><p v-if="!matches.length">没有匹配节点</p><small v-if="matches.length > 8">还有 {{ matches.length - 8 }} 项，请补充关键词。</small></div>
            <GraphView v-if="graph" :graph="graph" :selected="selectedId" :group="group" :layer="layer" :activity="activity" @select="choose"/><div v-else class="graph-error"><Icon name="network"/><p>{{ graphError || '正在构建知识网络…' }}</p><button v-if="graphError" class="quiet-button" @click="start('scan')" :disabled="busy">扫描并同步资料</button></div>
            <div class="growth-player"><button class="icon-button" :disabled="!learnedEvents.length" @click="togglePlayback" :aria-label="playing ? '暂停学习回放' : '回放已记录学习'"><Icon :name="playing ? 'pause' : 'play'"/></button><div class="playback-caption"><strong>{{ playbackEvent ? '回放已记录学习' : '知识生长记录' }}</strong><small>{{ playbackEvent ? date(playbackEvent.at) : '选择时间点，定位实际处理的资料' }}</small></div><input v-model.number="playbackIndex" type="range" min="-1" :max="Math.max(-1, learnedEvents.length - 1)" :disabled="!learnedEvents.length" aria-label="学习事件时间点"><span>{{ learnedEvents.length }} 次片段记录</span><button v-if="playbackIndex >= 0" class="text-button" @click="resetPlayback">退出回放</button></div>
          </div>
          <aside class="context-panel" aria-label="知识详情与活动">
            <template v-if="selectedNode"><div class="panel-label">知识详情 <button class="icon-button" @click="selectedId = ''" aria-label="关闭节点详情"><Icon name="close"/></button></div><span class="node-kind" :style="{color: colorFor(selectedNode)}">{{ KIND_LABELS[selectedNode.kind] }}</span><h2>{{ selectedNode.label }}</h2><span class="pill" :class="selectedNode.status">{{ statusFor(selectedNode) }}</span><p class="node-body">{{ selectedNode.summary }}</p><button v-if="selectedNode.source_id" class="outline-button full" @click="openSource(selectedNode.source_id)"><Icon name="source"/>回读原文 <Icon name="arrow"/></button><p v-if="selectedNode.path" class="path-text">{{ selectedNode.path }}</p><div v-if="selectedCard" class="inline-citations"><button v-for="(citation, i) in selectedCard.citations" :key="i" @click="openSource(citation.source_id, citation.revision, Math.floor(citation.offset / 16000) * 16000)"><small>{{ scopes[citation.scope] }} · 原文证据 {{ i + 1 }}</small><blockquote>{{ citation.quote }}</blockquote><span>{{ citation.title }} ↗</span></button><div class="review-actions"><button class="primary small" :disabled="busy || selectedCard.stale || selectedCard.status === 'accepted'" @click="review(selectedCard, 'accepted')">确认归纳</button><button class="quiet-button small" :disabled="busy || selectedCard.status === 'rejected'" @click="review(selectedCard, 'rejected')">排除</button></div></div><div class="panel-label relations-label">直接关联 <span>{{ selectedEdges.length }}</span></div><div class="related-nodes"><button v-for="edge in selectedEdges.slice(0, relationLimit)" :key="edge.source + edge.target" @click="choose(edge.source === selectedId ? edge.target : edge.source)"><i :style="{background: colorFor(other(edge))}"/><span>{{ other(edge).label }}<small>{{ edge.label }}</small></span><Icon name="arrow"/></button><button v-if="selectedEdges.length > relationLimit" class="text-button" @click="relationLimit += 20">再查看 {{ Math.min(20, selectedEdges.length - relationLimit) }} 条</button></div></template>
            <template v-else><div class="panel-label">知识正在积累<span class="live-indicator">LIVE</span></div><h2 class="context-intro">每一条连接，<br>都有来处<span>。</span></h2><p class="muted">{{ graph?.nodes.length.toLocaleString() || '—' }} 个节点，{{ company ? '关联企业资料与沉淀知识。' : '连接需求、功能、实现与沉淀知识。' }}</p><button v-if="!company" class="focus-topic" @click="choose('module:platform')"><span>从项目架构开始<Icon name="arrow"/></span><strong>四端项目全景</strong><small>总后台 · API · 店铺端 · 小程序</small></button><div class="panel-label activity-label">最近活动<button class="text-button" @click="tab = 'learning'">全部 ↗</button></div><div class="activity-feed"><button v-for="event in state.events.slice(0, 6)" :key="event.id" @click="event.source_id && selectSourceNode(event.source_id)"><i :class="event.kind"/><div><span>{{ eventLabel(event.kind) }}</span><strong>{{ event.title || (event.card_id ? cardTitle(event.card_id) : '知识复核') }}</strong><small>{{ date(event.at) }}</small></div></button><p v-if="!state.events.length" class="muted">添加资料后，真实处理活动会记录在这里。</p></div></template>
          </aside>
        </section>

        <section v-else-if="tab === 'learning'" class="content-scroll learning-page"><div class="learning-columns"><div><section class="surface job-surface"><div class="panel-label">更新中心<span class="pill" :class="running ? 'pending' : 'accepted'">{{ running ? '处理中' : state.counts.covered < state.counts.sources ? '有资料待继续' : '等待新资料' }}</span></div><h2>{{ running?.result.title || '把变化沉淀为可查的知识' }}</h2><p class="muted">扫描版本变化，分片提炼，逐字核对引文；成功后才推进已读进度。</p><div class="pipeline"><div v-for="(step, i) in pipeline" :key="step" :class="{current: running && (running.result.phase === 'compile' ? i === 2 : i === 0)}"><span>{{ String(i + 1).padStart(2, '0') }}</span><strong>{{ step }}</strong><i/></div></div><div class="job-actions"><button class="primary" @click="start('learn')" :disabled="busy"><Icon name="learn"/>学习 2 个正文片段</button><button class="outline-button" @click="start('scan')" :disabled="busy"><Icon name="refresh"/>仅扫描与同步</button></div><p class="surface-footnote">学习使用已配置模型；扫描不调用模型。PDF / 图片按已有边界解析，识别结果待校对。</p></section><div class="section-title"><h2>任务记录</h2><span>{{ state.runs.length }} 条最近记录</span></div><section v-for="run in state.runs" :key="run.id" class="surface run-card"><div class="run-card-head"><span class="run-icon"><Icon :name="run.kind === 'scan' ? 'refresh' : 'learn'"/></span><div><h3>{{ run.kind === 'scan' ? '资料扫描与同步' : '增量知识沉淀' }}</h3><small>{{ date(run.created) }}</small></div><span class="pill" :class="run.status">{{ runLabel(run.status) }}</span></div><p v-if="run.result.title" class="run-title">{{ run.result.title }}</p><p v-if="run.result.error" class="error-text">{{ run.result.error }}</p><div class="run-facts"><span><b>{{ run.result.units || 0 }}</b> 正文片段</span><span><b>{{ run.result.cards || 0 }}</b> 候选卡片</span><span v-if="run.result.scan"><b>{{ run.result.scan.new }}</b> 新增 / <b>{{ run.result.scan.changed }}</b> 变更</span><span v-if="run.result.usage?.total_tokens">{{ run.result.usage.total_tokens.toLocaleString() }} tokens</span></div><p v-if="run.result.remaining_sources != null" class="surface-footnote">任务结束时仍有 {{ run.result.remaining_sources }} 份资料未完成正文精读。</p></section><p v-if="!state.runs.length" class="empty-message">还没有学习记录，添加资料后开始第一次学习。</p></div><aside><section class="surface coverage-surface"><div class="panel-label">正文覆盖进度</div><div class="coverage-ring" :style="{'--coverage': coverage + '%'}"><div><strong>{{ coverage.toFixed(1) }}<small>%</small></strong><span>按完整资料计</span></div></div><p><strong>{{ state.counts.covered }}</strong> 份已精读，<strong>{{ state.counts.sources - state.counts.covered }}</strong> 份待继续</p><small class="muted">登记、索引和入库不等于模型已读完。每次预算用尽后，从成功片段继续。</small></section><section class="surface"><div class="panel-label">自动沉淀<Icon name="clock"/></div><template v-if="company"><label class="inbox-item"><input type="checkbox" :checked="state.schedule?.enabled" @change="setSchedule(($event.target as HTMLInputElement).checked, state.schedule?.time || '09:00')">每日自动学习</label><label class="inbox-item">启动时间 <input type="time" :value="state.schedule?.time || '09:00'" @change="setSchedule(state.schedule?.enabled || false, ($event.target as HTMLInputElement).value)"></label><p class="muted">工作台运行且已登录时，每天学习 2 个片段，使用企业模型额度。</p></template><template v-else><h2 class="schedule-time">09:00 <small>每天</small></h2><p class="muted">沿用 Codex 本机自动任务。电脑与 Codex 需要运行，时间可在自动任务面板调整。</p></template></section><section class="surface"><div class="panel-label">资料收件箱<span>{{ state.inbox.length }}</span></div><div v-for="file in state.inbox.slice(0, 8)" :key="file.name" class="inbox-item"><Icon name="source"/><span>{{ file.name.replace(/^[a-f0-9]{12}_/, '') }}<small>{{ file.state === 'indexed' ? '已登记' : file.state === 'changed' ? '内容变化，待同步' : '等待解析 / 登记' }} · {{ bytes(file.bytes) }}</small></span></div><p v-if="!state.inbox.length" class="muted">可上传 PDF、截图，或粘贴微信文字。</p><button class="outline-button full" @click="showUpload = true"><Icon name="upload"/>追加资料</button></section></aside></div></section>

        <section v-else-if="tab === 'library'" class="content-scroll library-page"><div class="content-toolbar"><div class="search-field"><Icon name="search"/><input v-model="query" placeholder="查找资料标题或路径" aria-label="查找资料"></div><select v-model="sourceScope" aria-label="筛选资料来源"><option value="all">全部来源身份</option><option v-for="(label, scope) in scopes" :key="scope" :value="scope">{{ label }}</option></select><span>{{ filteredSources.length }} 份</span></div><div class="source-table"><div class="source-table-header"><span>资料 / 来源定位</span><span>身份</span><span>正文精读</span><span>版本</span></div><button v-for="source in visibleSources" :key="source.id" class="source-row" @click="openSource(source.id)"><span class="source-name"><Icon name="source"/><span>{{ source.title }}<small>{{ source.path || source.local_attachment || '网页追加资料' }}</small></span></span><span class="pill" :class="source.scope">{{ scopes[source.scope] || source.scope }}</span><span class="source-progress"><span>{{ source.needs_scan ? '需要同步' : source.cursor >= source.size ? '已完成' : source.cursor ? '部分已读' : '尚未学习' }}</span><i><b :style="{width: Math.min(100, source.cursor / Math.max(1, source.size) * 100) + '%'}"/></i></span><code>{{ source.revision.slice(0, 8) }}</code></button></div><div v-if="filteredSources.length" class="source-page-controls" aria-label="资料分页"><span>第 {{ sourcePage + 1 }} / {{ sourcePages }} 页 · 每页 {{ sourcePageSize }} 份</span><button class="outline-button small" :disabled="sourcePage === 0" @click="sourcePage--">上一页</button><button class="outline-button small" :disabled="sourcePage + 1 >= sourcePages" @click="sourcePage++">下一页</button></div><p v-else class="empty-message">没有匹配资料。</p></section>

        <section v-else class="content-scroll review-page"><div class="content-toolbar"><div class="segmented"><button v-for="item in reviewFilters" :key="item.id" :class="{active: reviewFilter === item.id}" @click="reviewFilter = item.id">{{ item.label }}</button></div><span>确认归纳后仍保留原来源身份与版本</span></div><div class="review-grid"><article v-for="card in filteredCards" :key="card.id" class="surface knowledge-card" :class="{stale: card.stale}"><div class="card-kicker"><span>{{ kinds[card.kind] }}</span><span class="pill" :class="card.stale ? 'stale' : card.status">{{ card.stale ? '依据过期' : reviewLabels[card.status] }}</span></div><h2>{{ card.title }}</h2><p class="knowledge-body">{{ card.body }}</p><small v-if="card.duplicate_of" class="amber">存在内容相同的候选卡片，确认前请合并核对。</small><div class="card-citations"><button v-for="(citation, i) in card.citations" :key="i" @click="openSource(citation.source_id, citation.revision, Math.floor(citation.offset / 16000) * 16000)"><span><Icon name="link"/>证据 {{ i + 1 }}<em>{{ scopes[citation.scope] }}</em></span><blockquote>{{ citation.quote }}</blockquote><small>{{ citation.title }} <b>↗</b></small></button></div><div class="card-bottom"><small>{{ date(card.created) }}</small><div class="review-actions"><button v-if="card.status !== 'pending'" class="quiet-button small" :disabled="busy" @click="review(card, 'pending')">撤回复核</button><button v-if="card.status !== 'rejected'" class="quiet-button small" :disabled="busy" @click="review(card, 'rejected')">排除</button><button v-if="card.status !== 'accepted'" class="primary small" :disabled="busy || card.stale" @click="review(card, 'accepted')"><Icon name="check"/>确认归纳</button></div></div></article></div><div v-if="!filteredCards.length" class="empty-message"><Icon name="review"/><h2>这一组暂无卡片</h2><p>新的归纳会在学习完成后进入待确认列表。</p></div></section>
      </template>
      <footer class="studio-footer"><span><i class="status-light"/>本机外部知识记忆<span>·</span>{{ company ? '当前电脑企业资料' : '四个登记仓库' }}</span><span>最近扫描 {{ state?.last_scan ? date(state.last_scan) : '尚未扫描' }}</span><span>{{ company ? '原文与归纳保留版本' : '需求 / 实现 / 方案 / 讨论分别标识' }}</span></footer>
    </section>

    <div v-if="showUpload" class="modal-backdrop" @click.self="!uploading && (showUpload = false)"><section class="studio-modal import-modal" role="dialog" aria-modal="true" aria-labelledby="import-title"><div class="modal-head"><div><div class="eyebrow">CAPTURE KNOWLEDGE</div><h2 id="import-title">{{ company ? '追加企业资料' : '追加项目资料' }}</h2></div><button class="icon-button" @click="showUpload = false" :disabled="uploading" aria-label="关闭导入"><Icon name="close"/></button></div><div class="segmented"><button :class="{active: importMode === 'files'}" @click="importMode = 'files'">文件与截图</button><button :class="{active: importMode === 'text'}" @click="importMode = 'text'">粘贴聊天 / 文字</button></div><label v-if="importMode === 'files'" class="dropzone" @dragover.prevent @drop.prevent="dropFiles"><input type="file" multiple  :accept="company ? '.pdf,.xlsx,.png,.jpg,.jpeg,.webp,.txt,.md' : '.pdf,.png,.jpg,.jpeg,.webp,.txt,.md'" @change="pickFiles"><Icon name="upload"/><strong>{{ company ? '选择或拖入 PDF、Excel、图片、聊天截图' : '选择或拖入 PDF、图片、聊天截图' }}</strong><span>支持 UTF-8 TXT / Markdown · 单份不超过 20 MiB</span></label><div v-else class="text-import"><label>资料标题<input v-model="importTitle" placeholder="例如：供应商登录讨论 · 11月20日" maxlength="100"></label><label>正文<textarea v-model="importText" placeholder="粘贴聊天内容，保留说话人和时间便于后续查证。" rows="9"/></label></div><div v-if="files.length && importMode === 'files'" class="selected-files"><div v-for="(file, i) in files" :key="i"><Icon name="source"/><span>{{ file.name }}<small>{{ bytes(file.size) }}</small></span><button :disabled="uploading" @click="files.splice(i, 1)" aria-label="移除选中文件">×</button></div></div><p class="import-boundary"><Icon name="source"/>追加内容默认为「讨论 · 待确认」。加入收件箱后再执行学习；OCR 与归纳可回读原文，保留人工复核。</p><p v-if="importError" class="error-text" role="alert">{{ importError }}</p><div class="modal-actions"><span>{{ uploadMessage }}</span><button class="quiet-button" @click="showUpload = false" :disabled="uploading">关闭</button><button class="primary" @click="upload" :disabled="uploading || (importMode === 'files' ? !files.length : !importText.trim())"><Icon name="upload"/>{{ uploading ? '正在加入…' : '加入收件箱' }}</button></div></section></div>

    <div v-if="sourceRead || sourceLoading" class="modal-backdrop" @click.self="closeSource"><section class="studio-modal source-modal" role="dialog" aria-modal="true" aria-labelledby="source-title">
      <div class="modal-head"><div><div class="eyebrow">SOURCE EVIDENCE</div><h2 id="source-title">{{ sourceRead?.source.title || '正在读取原文' }}</h2></div><button class="icon-button" @click="closeSource" aria-label="关闭原文"><Icon name="close"/></button></div>
      <template v-if="sourceRead"><div class="source-meta"><span class="pill" :class="sourceRead.source.scope">{{ scopes[sourceRead.source.scope] }}</span><code>{{ sourceRead.revision.slice(0, 16) }}</code><span>{{ sourceRead.historical ? '历史引文版本' : '最近扫描版本' }}</span><a v-if="sourceRead.original_url && !sourceRead.needs_scan" :href="sourceRead.original_url" @click.prevent="readOriginal(sourceRead.original_url)" class="text-button">查看本地原件 ↗</a></div>
      <p v-if="sourceRead.needs_scan" class="notice">本地原件已经变化；此处展示保存的证据快照，请同步后核对新版本。</p><p v-if="sourceRead.source.path" class="path-text">{{ sourceRead.source.path }}</p>
      <pre class="source-text">{{ sourceRead.text }}</pre><div class="source-page-controls"><span>字符 {{ sourceRead.offset + 1 }}–{{ sourceRead.offset + sourceRead.text.length }} / {{ sourceRead.total }}</span><button class="outline-button small" :disabled="sourceRead.offset === 0 || sourceLoading" @click="readPage(Math.max(0, sourceRead.offset - 16000))">上一段</button><button class="outline-button small" :disabled="sourceRead.next_offset === null || sourceLoading" @click="readPage(sourceRead.next_offset!)">下一段</button></div></template>
    </section></div>
    <div v-if="toast" class="studio-toast" role="status"><Icon name="check"/>{{ toast }}</div>
  </main>
</template>

<script setup lang="ts">
import {computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch} from 'vue'
import Icon from './Icon.vue'
import GraphView from './GraphView.vue'
import ChatPanel from './ChatPanel.vue'
import TopicsPanel from './TopicsPanel.vue'
import {ApiError, api, base64, openOriginal, type Card, type StudioState, type SourceRead} from './api'
import {GROUP_COLORS, KIND_LABELS, colorFor, statusFor, searchNodes, validateGraph, type AtlasGraph, type AtlasEdge} from '../atlas/atlasModel'
type Tab = 'chat' | 'topics' | 'network' | 'learning' | 'library' | 'review'
const props = withDefaults(defineProps<{embedded?: boolean; initialTab?: Tab}>(), {embedded: false, initialTab: 'chat'})
const emit = defineEmits<{navigate: [tab: Tab]}>()
const company = import.meta.env.VITE_YIGE_KNOWLEDGE_COMPANY === '1'
const companyDescriptions: Record<Tab, string> = {chat: '按本机证据回答，保留出处。', topics: '从已积累的资料和候选知识查阅专题。', network: '查看本机资料、归纳及原文引用关系。', learning: '扫描变化、提炼知识、核对引用和查看进度。', library: '回读当前与历史资料版本。', review: '核实归纳和原文出处。'}
const tabs = [{id: 'chat', icon: 'chat', label: '知识对话'}, {id: 'topics', icon: 'book', label: '知识专题'}, {id: 'network', icon: 'network', label: '知识网络'}, {id: 'learning', icon: 'learn', label: '持续学习'}, {id: 'library', icon: 'library', label: '资料与版本'}, {id: 'review', icon: 'review', label: '知识复核'}] as const
const headings: Record<Tab, string[]> = {chat: ['从一个问题，', '连接整个项目。'], topics: ['让知识，', '有章可循。'], network: ['项目的记忆，', '正在连接。'], learning: ['让每一次变化，', '留下知识。'], library: ['所有结论，', '都有出处。'], review: ['把候选归纳，', '变成可靠记忆。']}
const descriptions = {chat: '连接当前资料与持续学习，回答保留原文和待核状态。', topics: '按业务专题阅读功能、上下游关系、差异与验收依据。', network: '从当前四端源码重新建立项目关系，每条连接可回读。', learning: '看清今天读了什么、提炼了什么，还有哪些资料需要继续。', library: '源码、原型、需求与原有记录分开保存；业务项目保持只读。', review: '先核对引文，再确认判断。依据变化后，相关归纳自动退出有效集合。'}
const repositoryNames: Record<string, string> = {backend: 'API服务', platform_pc: '总后台', tenant_pc: '店铺端', tenant_mini: '小程序端'}
const scopes: Record<string, string> = {requirements: '正式需求 · 离线', implementation: '当前源码 · 静态观察', plans: '设计方案', discussion: '讨论 · 待确认', records: '原有记录 · 待核', prototype: '原型 / 交互', historical: '旧版本源码', schema: '数据库 · 结构快照'}
const kinds: Record<string, string> = {fact: '资料要点', decision: '决策记录', conflict: '差异待核', question: '待确认问题'}
const reviewLabels: Record<string, string> = {pending: '待确认', accepted: '已确认', rejected: '已排除'}
const reviewFilters = [{id: 'pending', label: '待确认'}, {id: 'accepted', label: '已确认'}, {id: 'stale', label: '依据过期'}, {id: 'rejected', label: '已排除'}, {id: 'all', label: '全部'}]
const pipeline = ['版本扫描', '资料分片', '知识提炼', '引文核验', '保存待复核']
const ready = ref(false), signedIn = ref(false), email = ref(''), password = ref(''), error = ref(''), acting = ref(false), loading = ref(false)
const state = shallowRef<StudioState | null>(null), graph = shallowRef<AtlasGraph | null>(null), graphError = ref('')
const tab = ref<Tab>(props.initialTab), query = ref(''), group = ref('all'), layer = ref('all'), sourceScope = ref('all'), reviewFilter = ref('pending')
watch(() => props.initialTab, value => {tab.value = value})
watch(tab, value => {if (props.embedded) emit('navigate', value)})
const selectedId = ref(''), relationLimit = ref(12), toast = ref(''), playbackIndex = ref(-1), playing = ref(false)
const showUpload = ref(false), importMode = ref('files'), files = ref<File[]>([]), importTitle = ref(''), importText = ref(''), uploading = ref(false), importError = ref(''), uploadMessage = ref('')
const sourceRead = shallowRef<SourceRead | null>(null), sourceLoading = ref(false)
const overlayActive = computed(() => showUpload.value || !!sourceRead.value || sourceLoading.value)
const running = computed(() => state.value?.runs.find(r => ['queued', 'running'].includes(r.status)))
const busy = computed(() => acting.value || !!running.value)
const coverage = computed(() => state.value ? state.value.counts.covered / Math.max(1, state.value.counts.sources) * 100 : 0)
const nodes = computed(() => new Map(graph.value?.nodes.map(n => [n.id, n]) || []))
const selectedNode = computed(() => nodes.value.get(selectedId.value))
const selectedCard = computed(() => state.value?.cards.find(c => c.id === selectedNode.value?.card_id))
const selectedEdges = computed(() => (graph.value?.edges || []).filter(e => e.source === selectedId.value || e.target === selectedId.value))
const matches = computed(() => searchNodes(graph.value?.nodes || [], query.value))
const filteredSources = computed(() => (state.value?.sources || []).filter(s => s.present && (sourceScope.value === 'all' || s.scope === sourceScope.value) && (s.title + s.path).toLowerCase().includes(query.value.toLowerCase())))
const sourcePageSize = 50, sourcePage = ref(0)
const sourcePages = computed(() => Math.max(1, Math.ceil(filteredSources.value.length / sourcePageSize)))
const visibleSources = computed(() => filteredSources.value.slice(sourcePage.value * sourcePageSize, (sourcePage.value + 1) * sourcePageSize))
watch([query, sourceScope], () => {sourcePage.value = 0})
watch(sourcePages, pages => {sourcePage.value = Math.min(sourcePage.value, pages - 1)})
const filteredCards = computed(() => (state.value?.cards || []).filter(c => reviewFilter.value === 'all' || (reviewFilter.value === 'stale' ? c.stale : !c.stale && c.status === reviewFilter.value)))
const learnedEvents = computed(() => (state.value?.events || []).filter(e => e.kind === 'learned').toReversed())
const playbackEvent = computed(() => learnedEvents.value[playbackIndex.value])
const activity = computed(() => {
  const event = playbackEvent.value
  if (!event) return new Set<string>()
  const ids = ['document:' + event.source_id]
  for (const card of state.value?.cards || []) if (card.citations.some(c => c.source_id === event.source_id)) ids.push('card:' + card.id)
  return new Set(ids)
})
let timer: ReturnType<typeof setTimeout> | undefined, toastTimer: ReturnType<typeof setTimeout> | undefined, playTimer: ReturnType<typeof setInterval> | undefined, alive = true, sourceVersion = 0, lastGraphSignature = ''
function date(value: string) {return new Date(value).toLocaleString('zh-CN', {month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false})}
function bytes(value: number) {return value < 1024 * 1024 ? (value / 1024).toFixed(1) + ' KB' : (value / 1024 / 1024).toFixed(1) + ' MiB'}
function phaseLabel(value?: string) {return ({scan: '扫描资料中', compile: '提炼与核验中', finished: '任务已完成'} as Record<string, string>)[value || ''] || '任务处理中'}
function runLabel(value: string) {return ({queued: '已排队', running: '处理中', partial: '本次完成 · 待继续', completed: '已完成', failed: '失败 · 保留进度', interrupted: '已中断'} as Record<string, string>)[value] || value}
function eventLabel(value: string) {return ({new: '登记新资料', changed: '来源版本变化', missing: '来源已移除', learned: '完成片段学习', review: '人工复核', inbox: '资料进入收件箱'} as Record<string, string>)[value] || value}
function cardTitle(id: string) {return state.value?.cards.find(c => c.id === id)?.title || '知识卡片'}
function other(edge: AtlasEdge) {return nodes.value.get(edge.source === selectedId.value ? edge.target : edge.source)!}
function notify(message: string) {toast.value = message; clearTimeout(toastTimer); toastTimer = setTimeout(() => toast.value = '', 4000)}
function choose(id: string) {if (!nodes.value.has(id)) return; selectedId.value = id; relationLimit.value = 12; group.value = 'all'; layer.value = 'all'; query.value = ''; tab.value = 'network'}
function selectSourceNode(id: string) {choose('document:' + id)}
async function loadGraph() {try {graph.value = validateGraph(await api<AtlasGraph>('graph')); graphError.value = ''} catch (e) {graphError.value = e instanceof Error ? e.message : '图谱需要同步'; graph.value = null}}
async function refresh(force = false) {
  if (!signedIn.value || loading.value) return
  loading.value = true
  try {
    const data = await api<StudioState>('state')
    if (!alive) return
    state.value = data
    const signature = data.last_scan + ':' + data.cards.map(c => c.id + c.status + c.stale).join(',')
    if (force || signature !== lastGraphSignature) {lastGraphSignature = signature; await loadGraph()}
    error.value = ''
  } catch (e) {if (e instanceof ApiError && e.status === 401) signedIn.value = false; error.value = e instanceof Error ? e.message : '资料读取失败'}
  finally {loading.value = false}
}
async function poll() {await refresh(); if (alive) timer = setTimeout(poll, running.value ? 3000 : 15000)}
async function login() {acting.value = true; try {await api('session', {email: email.value, password: password.value}); signedIn.value = true; password.value = ''; await refresh(true)} catch (e) {error.value = e instanceof Error ? e.message : '登录失败'} finally {acting.value = false}}
async function logout() {await api('logout', {}); signedIn.value = false; state.value = null; graph.value = null}
async function start(kind: 'learn' | 'scan') {acting.value = true; try {await api('runs', {kind, max_units: 2}); tab.value = 'learning'; notify(kind === 'scan' ? '扫描任务已启动，不调用模型' : '学习任务已启动，最多处理 2 个正文片段'); await refresh()} catch (e) {error.value = e instanceof Error ? e.message : '无法启动任务'} finally {acting.value = false}}
async function review(card: Card, decision: string) {acting.value = true; try {await api('cards/' + card.id + '/review', {decision}); notify(decision === 'accepted' ? '归纳已确认，来源身份与引文版本保留' : decision === 'pending' ? '已撤回复核' : '已排除归纳，保留记录'); await refresh(true)} catch (e) {error.value = e instanceof Error ? e.message : '复核失败'} finally {acting.value = false}}
async function openSource(id: string, revision = '', offset = 0) {const version = ++sourceVersion; sourceLoading.value = true; try {const data = await api<SourceRead>('sources/' + encodeURIComponent(id) + '?revision=' + encodeURIComponent(revision) + '&offset=' + offset); if (version === sourceVersion) sourceRead.value = data} catch (e) {error.value = e instanceof Error ? e.message : '原文读取失败'} finally {if (version === sourceVersion) sourceLoading.value = false}}
function closeSource() {sourceVersion++; sourceRead.value = null; sourceLoading.value = false}
async function readOriginal(path: string) {try {await openOriginal(path)} catch (e) {error.value = e instanceof Error ? e.message : '无法打开原件'}}
async function setSchedule(enabled: boolean, time: string) {
  try { await api('schedule', {enabled, time}); await refresh(true) }
  catch (e) { error.value = e instanceof Error ? e.message : '自动学习设置未保存' }
}
function readPage(offset: number) {if (sourceRead.value) void openSource(sourceRead.value.source.id, sourceRead.value.revision, offset)}
function pickFiles(event: Event) {files.value.push(...Array.from((event.target as HTMLInputElement).files || [])); (event.target as HTMLInputElement).value = ''; uploadMessage.value = ''}
function dropFiles(event: DragEvent) {files.value.push(...Array.from(event.dataTransfer?.files || [])); uploadMessage.value = ''}
async function upload() {
  uploading.value = true; importError.value = ''; uploadMessage.value = ''
  try {
    if (importMode.value === 'text') {
      const name = (importTitle.value.trim() || '追加讨论_' + new Date().toISOString().slice(0, 10)).replace(/[<>:"/\\|?*]/g, '_') + '.md'
      await api('inbox', {name, base64: base64(new TextEncoder().encode(importText.value))})
      importText.value = ''; importTitle.value = ''
    } else {
      while (files.value.length) {
        const file = files.value[0]
        if (file.size > 20 * 1024 * 1024) throw new Error(file.name + ' 超过 20 MiB')
        await api('inbox', {name: file.name, base64: base64(new Uint8Array(await file.arrayBuffer()))})
        files.value.shift()
      }
    }
    uploadMessage.value = '已加入收件箱，可到「持续学习」执行扫描或提炼。'; notify('资料已加入收件箱'); await refresh()
  } catch (e) {importError.value = e instanceof Error ? e.message : '资料未能导入'} finally {uploading.value = false}
}
function togglePlayback() {playing.value = !playing.value; clearInterval(playTimer); if (playing.value) {if (playbackIndex.value < 0 || playbackIndex.value >= learnedEvents.value.length - 1) playbackIndex.value = 0; playTimer = setInterval(() => {if (playbackIndex.value < learnedEvents.value.length - 1) playbackIndex.value++; else {playing.value = false; clearInterval(playTimer)}}, 2400)}}
function resetPlayback() {playing.value = false; clearInterval(playTimer); playbackIndex.value = -1}
let returnFocus: HTMLElement | null = null
watch(overlayActive, async active => {
  if (active) returnFocus = document.activeElement as HTMLElement
  await nextTick()
  if (active) document.querySelector<HTMLButtonElement>('[role="dialog"] button')?.focus()
  else if (returnFocus?.isConnected) returnFocus.focus()
})
function onKey(event: KeyboardEvent) {
  const dialog = document.querySelector<HTMLElement>('[role="dialog"]')
  if (dialog && event.key === 'Tab') {
    const controls = Array.from(dialog.querySelectorAll<HTMLElement>('button:not(:disabled),a[href],input:not([type=hidden]),textarea,[tabindex="0"]'))
    const first = controls[0], last = controls.at(-1)
    if (event.shiftKey && document.activeElement === first) {event.preventDefault(); last?.focus()}
    else if (!event.shiftKey && document.activeElement === last) {event.preventDefault(); first?.focus()}
  }
  if (event.key === 'Escape') {if (!uploading.value) showUpload.value = false; closeSource()}
  if (!dialog && event.key === '/' && !(event.target as HTMLElement)?.matches('input,textarea,select')) {event.preventDefault(); document.querySelector<HTMLInputElement>('.search-field input')?.focus()}
}
onMounted(async () => {
  document.addEventListener('keydown', onKey)
  try {
    const ticket = props.embedded ? null : new URLSearchParams(location.hash.slice(1)).get('ticket')
    if (ticket) {history.replaceState(null, '', location.pathname); await api('session', {ticket}); signedIn.value = true}
    else signedIn.value = (await api<{authenticated: boolean}>('session')).authenticated
    await refresh(true)
    if (props.embedded) {
      const params = new URLSearchParams(location.search)
      const source = params.get('source')
      if (source) await openSource(source, params.get('revision') || '', Math.max(0, Number(params.get('offset')) || 0))
    }
  } catch (e) {error.value = e instanceof Error ? e.message : '无法连接本机服务'}
  finally {ready.value = true; timer = setTimeout(poll, 3000)}
})
onBeforeUnmount(() => {alive = false; clearTimeout(timer); clearTimeout(toastTimer); clearInterval(playTimer); document.removeEventListener('keydown', onKey)})
</script>
