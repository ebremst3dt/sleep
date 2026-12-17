<script lang="ts">
	import { downloadAudit, getAudit } from '../lib/api';
	import { saveFile } from '../lib/download';
	import { names } from '../lib/names.svelte';
	import { text } from '../lib/session.svelte';
	import type { AuditAction, AuditFilter, AuditPage } from '../lib/types';

	let { platform, manyClusters }: { platform: string; manyClusters: boolean } = $props();

	// Every kind of action: the type makes sure that none is left out.
	const ACTIONS: Record<AuditAction, string> = {
		'user.first_sign_in': 'First login',
		'user.sign_in': 'Logged in',
		'user.sign_out': 'Logged out',
		'role.create': 'Created role',
		'role.change': 'Changed role',
		'role.delete': 'Deleted role',
		'request.submit': 'Submitted request',
		'request.approve': 'Approved request',
		'request.reject': 'Rejected request',
		'request.withdraw': 'Withdrew request',
		'request.approval_failed': 'Approval failed',
		'person.roles': 'Changed whose role',
		'role.granters': 'Changed granters',
		'snapshot.take': 'Took snapshot',
		'snapshot.download': 'Opened snapshot',
		'snapshot.restore': 'Restored snapshot',
		'roles.import': 'Imported roles',
		'audit.download': 'Downloaded audit'
	};
	const PAGE = 200;

	let action = $state<AuditAction | ''>('');
	let days = $state<number | 'between'>(30); // 0 = all time
	let from = $state('');
	let to = $state('');
	let search = $state('');
	let searched = $state(''); // what is asked for, once the typing pauses
	let limit = $state(PAGE);
	let page = $state.raw<AuditPage | null>(null);
	let error = $state('');
	let downloading = $state(false);

	const midnight = (day: string, plus = 0) => {
		const date = day ? new Date(`${day}T00:00`) : new Date(new Date().toDateString());
		date.setDate(date.getDate() + plus);
		return date.toISOString();
	};
	const chosen = $derived<AuditFilter>({
		action: action || null,
		since:
			days === 'between' ? (from ? midnight(from) : null) : days ? midnight('', -days) : null,
		before: days === 'between' && to ? midnight(to, 1) : null,
		text: searched
	});

	$effect(() => {
		const typed = search.trim();
		const pause = setTimeout(() => (searched = typed), 250);
		return () => clearTimeout(pause);
	});

	let asked = 0;
	async function load(filter: AuditFilter, most: number) {
		const ask = ++asked;
		try {
			const found = await getAudit(filter, most);
			if (ask !== asked) return; // something else was chosen in the meantime
			page = found;
			error = '';
		} catch (failure) {
			if (ask === asked) error = text(failure);
		}
	}
	$effect(() => void load(chosen, limit));

	async function download() {
		downloading = true;
		try {
			const today = time(new Date().toISOString()).slice(0, 10);
			saveFile(await downloadAudit(chosen), `pomegrant-audit-${platform}-${today}.csv`);
			await load(chosen, limit); // the download is in it
		} catch (failure) {
			error = text(failure);
		}
		downloading = false;
	}

	const time = (iso: string) =>
		new Date(iso).toLocaleString('sv-SE', { dateStyle: 'short', timeStyle: 'medium' });
</script>

<svelte:window onfocus={() => load(chosen, limit)} />

<div class="top">
	<h1>Audit</h1>
	<div class="bar">
		<input
			type="search"
			data-search
			placeholder="Search person, role, request, note…"
			aria-label="Search the audit"
			bind:value={search}
		/>
		<select aria-label="Action" bind:value={action}>
			<option value="">All actions</option>
			{#each Object.entries(ACTIONS) as [value, label] (value)}
				<option {value}>{label}</option>
			{/each}
		</select>
		<select aria-label="Period" bind:value={days}>
			<option value={7}>Last 7 days</option>
			<option value={30}>Last 30 days</option>
			<option value={365}>Last year</option>
			<option value={0}>All time</option>
			<option value="between">Between two days</option>
		</select>
		{#if days === 'between'}
			<input type="date" aria-label="First day" max={to || undefined} bind:value={from} />
			<input type="date" aria-label="Last day" min={from || undefined} bind:value={to} />
		{/if}
		<button disabled={downloading} onclick={download}>Download as CSV</button>
	</div>
</div>

{#if error}<p class="notice warn" role="alert">{error}</p>{/if}

<div class="card pane">
	{#if page}
		{#if page.entries.length}
			<table>
				<thead>
					<tr>
						<th>When</th>
						<th>Who</th>
						<th>Action</th>
						{#if manyClusters}<th>Cluster</th>{/if}
						<th>What</th>
						<th>Note</th>
					</tr>
				</thead>
				<tbody>
					{#each page.entries as entry (entry.id)}
						{@const several = entry.cluster?.includes(', ')}
						<tr>
							<td class="mono when">{time(entry.at)}</td>
							<td title={entry.person_id}>{entry.person_name}</td>
							<td class:warn={entry.action === 'request.approval_failed' || !entry.answered}>
								{ACTIONS[entry.action]}
								{#if !entry.answered}
									<span class="badge" title="rolekeeper did not answer, so it is not known whether it was saved"
										>not confirmed</span
									>
								{/if}
							</td>
							{#if manyClusters}<td>{entry.cluster ?? ''}</td>{/if}
							<td>
								{#if entry.what}<div>{names.showIn(entry.what, several)}</div>{/if}
								{#each entry.details as line, index (index)}
									<div class="mono line">{names.showIn(line, several)}</div>
								{/each}
							</td>
							<td class="note">{names.showIn(entry.note ?? '', several)}</td>
						</tr>
					{/each}
				</tbody>
			</table>
			{#if page.more}
				<p class="more">
					<button onclick={() => (limit += PAGE)}>Show older</button>
					<span class="muted small">Showing the latest {page.entries.length}.</span>
				</p>
			{/if}
		{:else}
			<p class="muted">Nothing was recorded that matches this.</p>
		{/if}
	{:else if !error}
		<p class="muted">Loading…</p>
	{/if}
</div>

<style>
	p {
		margin: 0;
	}
	.top,
	.bar {
		display: flex;
		flex-wrap: wrap;
		gap: 0.5rem;
	}
	.top {
		align-items: flex-start;
		justify-content: space-between;
		gap: 1rem;
		margin-bottom: 1rem;
	}
	.bar {
		flex: 1;
		justify-content: flex-end;
	}
	/* as high as the buttons, so the pane starts where the other tabs' do */
	.bar > * {
		height: 33px;
	}
	.bar [type='search'] {
		flex: 1 1 14rem;
		max-width: 24rem;
	}
	.notice {
		margin-bottom: 1rem;
	}
	.pane {
		padding-top: 0;
	}
	.pane > p:first-child {
		padding-top: 1rem;
	}
	table {
		width: 100%;
		border-collapse: collapse;
		font-size: 0.88rem;
	}
	th {
		text-align: left;
		font-size: 0.75rem;
		font-weight: 600;
		color: var(--text-dim);
	}
	/* stays when the entries scroll */
	thead th {
		position: sticky;
		top: 0;
		padding-top: 1rem;
		background: var(--bg-elev);
	}
	th,
	td {
		padding: 0.45rem 1rem 0.45rem 0;
		border-bottom: 1px solid var(--border);
		vertical-align: top;
	}
	tbody tr:last-child td {
		border-bottom: 0;
	}
	.when,
	td:nth-child(2),
	td:nth-child(3) {
		white-space: nowrap;
	}
	.mono {
		font-size: 0.78rem;
		line-height: 1.6;
	}
	.line {
		color: var(--text-dim);
	}
	.note {
		max-width: 24rem;
		white-space: pre-wrap;
		overflow-wrap: anywhere;
	}
	.warn {
		color: var(--warn);
	}
	.more {
		margin-top: 1rem;
	}
</style>
