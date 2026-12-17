<script lang="ts">
	import Dialog from '../components/Dialog.svelte';
	import PomeEditor from '../components/PomeEditor.svelte';
	import PomeText from '../components/PomeText.svelte';
	import { applyPome, comparePome, getPome, getSnapshots, takeSnapshot } from '../lib/api';
	import { clusters } from '../lib/clusters.svelte';
	import { saveFile } from '../lib/download';
	import { granters } from '../lib/granters.svelte';
	import { inbox } from '../lib/inbox.svelte';
	import { keys } from '../lib/keys.svelte';
	import { names } from '../lib/names.svelte';
	import { people } from '../lib/people.svelte';
	import { text } from '../lib/session.svelte';
	import type { Chosen, Difference, Snapshot, Snapshots } from '../lib/types';

	let { platform }: { platform: string } = $props();

	interface Asked {
		chosen: Chosen;
		title: string;
		difference: Difference;
	}
	interface Shown {
		title: string;
		pome: string;
		file: string;
	}

	let found = $state.raw<Snapshots | null>(null);
	let cluster = $state(''); // what to export. '' = every cluster
	let written = $state(''); // what to import
	let checked = $state.raw<Difference | null>(null); // what importing it would change
	let busy = $state(false);
	let error = $state('');
	let done = $state('');
	let problems = $state.raw<string[]>([]); // what could not be saved
	let asked = $state.raw<Asked | null>(null); // about to be done, and what that would change
	let shown = $state.raw<Shown | null>(null);

	async function load() {
		found = await getSnapshots();
	}
	async function act(action: () => Promise<void>) {
		busy = true;
		error = done = '';
		problems = [];
		try {
			await action();
		} catch (failure) {
			error = names.showIn(text(failure));
		}
		busy = false;
	}
	$effect(() => void act(load));

	const time = (iso: string) =>
		new Date(iso).toLocaleString('sv-SE', { dateStyle: 'short', timeStyle: 'medium' });
	const size = (bytes: number) => `${(bytes / 1000).toFixed(1)} kB`;
	const count = (number: number, what: string) =>
		number === 1 ? `1 ${what}` : `${number} ${what}s`;

	async function read(snapshot?: Snapshot): Promise<Shown> {
		const at = time(snapshot?.taken_at ?? new Date().toISOString());
		const digits = at.replace(/\D/g, '');
		const part = snapshot || !cluster ? '' : `${cluster}-`;
		return {
			title: snapshot ? `Snapshot ${at}` : cluster || 'All clusters',
			pome: await getPome(snapshot ? { snapshot: snapshot.id } : { cluster }),
			file: `pomegrant-${platform}-${part}${digits.slice(0, 8)}-${digits.slice(8)}.pome`
		};
	}
	const view = (snapshot?: Snapshot) => act(async () => void (shown = await read(snapshot)));
	const save = ({ pome, file }: Shown) => saveFile(new Blob([pome], { type: 'text/plain' }), file);
	const download = (snapshot?: Snapshot) => act(async () => save(await read(snapshot)));

	const take = () =>
		act(async () => {
			await takeSnapshot();
			await load();
		});
	const ask = (chosen: Chosen, title: string) =>
		act(async () => void (asked = { chosen, title, difference: await comparePome(chosen) }));
	const apply = () =>
		act(async () => {
			if (!asked) return;
			const { chosen } = asked;
			asked = null;
			problems = await applyPome(chosen);
			if (!problems.length) {
				done = chosen.restore ? 'Restored.' : 'Imported.';
				if ('text' in chosen) written = '';
			}
			await Promise.all([load(), people.refresh(), granters.refresh(), inbox.refresh()]);
		});
</script>

<div class="top">
	<h1>Admin</h1>
</div>

{#if error}<p class="notice warn" role="alert">{error}</p>{/if}
{#if done}<p class="notice ok" role="status">{done}</p>{/if}
{#if problems.length}
	<div class="notice warn" role="alert">
		Not everything was saved:
		<ul>
			{#each problems as problem (problem)}<li>{names.showIn(problem)}</li>{/each}
		</ul>
	</div>
{/if}

<div class="card pane">
	<h2>Export</h2>
	<div class="row">
		<select aria-label="Cluster to export" bind:value={cluster}>
			<option value="">All clusters</option>
			{#each clusters.all as { name } (name)}<option value={name}>{name}</option>{/each}
		</select>
		<button disabled={busy} onclick={() => view()}>Open</button>
		<button disabled={busy} onclick={() => download()}>Download</button>
	</div>

	<h2>Import</h2>
	<PomeEditor
		label="Roles in Pome notation"
		placeholder={'--cluster local\n--role human_alice --id SE2321000016-AB12\n  --read warehouse_raw:2027-06-30'}
		rows={7}
		check={(text) => comparePome({ restore: false, text })}
		bind:written
		bind:answer={checked}
	/>
	<div class="row">
		<label class="button"
			>Choose a file…<input
				type="file"
				accept=".pome,.txt,text/plain"
				onchange={async ({ currentTarget }) => {
					const file = currentTarget.files?.[0];
					if (file) written = await file.text();
					currentTarget.value = '';
				}}
			/></label
		>
		<button
			class="primary"
			disabled={busy || !written.trim()}
			title="The roles in the text become what it says. Other roles are left alone."
			onclick={() => ask({ restore: false, text: written }, 'Import')}>Import…</button
		>
		<button
			class="danger"
			disabled={busy || !written.trim()}
			title="The same, and roles that are not in the text are deleted."
			onclick={() => ask({ restore: true, text: written }, 'Restore from the text')}>Restore…</button
		>
		<button class="link" onclick={() => (keys.guideOpen = true)}>Pome notation</button>
	</div>

	<h2>Snapshots</h2>
	{#if found}
		{@const { hours, days, most } = found.settings}
		<div class="row">
			<button disabled={busy} onclick={take}>Snapshot now</button>
			<span class="muted small"
				>Every {hours === 1 ? 'hour' : `${hours} hours`} if something has changed, kept {count(
					days,
					'day'
				)}, at most {most} · {found.snapshots.length} now</span
			>
		</div>
		{#if found.snapshots.length}
			<table>
				<thead><tr><th>When</th><th>Note</th><th>Size</th><th></th></tr></thead>
				<tbody>
					{#each found.snapshots as snapshot (snapshot.id)}
						<tr>
							<td class="mono"
								>{time(snapshot.taken_at)}
								{#if snapshot.current}<span class="badge">current</span>{/if}</td
							>
							<td>{snapshot.note ?? ''}</td>
							<td>{size(snapshot.bytes)}</td>
							<td class="does">
								<button disabled={busy} onclick={() => view(snapshot)}>Open</button>
								<button disabled={busy} onclick={() => download(snapshot)}>Download</button>
								<button
									class="danger"
									disabled={busy || snapshot.current}
									title={snapshot.current ? 'Nothing has changed since it was taken' : undefined}
									onclick={() =>
										ask(
											{ restore: true, snapshot: snapshot.id },
											`Restore the snapshot from ${time(snapshot.taken_at)}`
										)}>Restore…</button
								>
							</td>
						</tr>
					{/each}
				</tbody>
			</table>
		{/if}
	{:else if !error}
		<p class="muted">Loading…</p>
	{/if}
</div>

{#if shown}
	{@const now = shown}
	<Dialog title={now.title} onclose={() => (shown = null)}>
		<PomeText text={now.pome} />
		{#snippet buttons()}<button onclick={() => save(now)}>Download</button>{/snippet}
	</Dialog>
{/if}

{#if asked}
	{@const { chosen, title, difference } = asked}
	{@const wrong = difference.problems.length > 0}
	{@const nothing = !difference.clusters.length &&
		!difference.people.length &&
		!difference.granters.length}
	<Dialog
		{title}
		close={wrong || nothing ? 'Close' : 'Cancel'}
		onclose={() => (asked = null)}
		buttons={wrong || nothing ? undefined : go}
	>
		{#if wrong}
			<p>Nothing can be saved until this is corrected:</p>
			<ul>
				{#each difference.problems as { line, message }, index (index)}
					<li><span class="mono late">line {line}</span> {names.showIn(message)}</li>
				{/each}
			</ul>
		{:else}
			{#if nothing}
				<p>Nothing would change.</p>
			{:else}
				<p class="muted small">
					A snapshot is taken first, so this can be undone. {chosen.restore
						? 'A role that comes back has no password, and not what it was granted on schemas.'
						: ''}
				</p>
			{/if}
			{#each difference.clusters as { cluster, saved, deleted } (cluster)}
				<h2><span class="badge">{cluster}</span></h2>
				<ul>
					{#each saved as { role, is_new, lines } (role)}
						<li>
							<span class="mono" title={role}>{names.show(role, false)}</span>
							{#if is_new}<span class="badge">new</span>{/if}
							<span class="muted small">{names.showIn(lines.join(', '), false)}</span>
						</li>
					{/each}
					{#each deleted as role (role)}
						<li>
							<span class="mono" title={role}>{names.show(role, false)}</span>
							<span class="badge late">deleted</span>
						</li>
					{/each}
				</ul>
			{/each}
			{#if difference.people.length}
				<h2>People</h2>
				<ul>
					{#each difference.people as { name, lines }, index (index)}
						<li>{name} <span class="muted small">{names.showIn(lines.join(', '), true)}</span></li>
					{/each}
				</ul>
			{/if}
			{#if difference.granters.length}
				<h2>Granters</h2>
				<ul>
					{#each difference.granters as line (line)}<li>{names.showIn(line, true)}</li>{/each}
				</ul>
			{/if}
			{#each difference.notes as note (note)}
				<p class="muted small">{names.showIn(note, true)}</p>
			{/each}
		{/if}
	</Dialog>
	{#snippet go()}
		<button class={chosen.restore ? 'danger' : 'primary'} disabled={busy} onclick={apply}
			>{chosen.restore ? 'Restore' : 'Import'}</button
		>
	{/snippet}
{/if}

<style>
	p,
	h2 {
		margin: 0;
	}
	.top {
		min-height: 33px;
		margin-bottom: 1rem;
	}
	.notice {
		margin-bottom: 1rem;
	}
	.pane {
		display: flex;
		flex-direction: column;
		gap: 0.75rem;
	}
	/* they scroll in the pane, and are not squeezed into it */
	.pane > * {
		flex-shrink: 0;
	}
	.pane > h2:not(:first-child) {
		margin-top: 0.75rem;
	}
	.row {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.5rem;
	}
	input[type='file'] {
		position: absolute;
		width: 1px;
		height: 1px;
		opacity: 0;
	}
	label.button {
		position: relative;
	}
	label.button:focus-within {
		outline: 2px solid var(--accent);
		outline-offset: 2px;
	}
	.link {
		border: 0;
		background: none;
		color: var(--accent);
	}
	.link:hover {
		text-decoration: underline;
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
	th,
	td {
		padding: 0.4rem 1rem 0.4rem 0;
		border-bottom: 1px solid var(--border);
	}
	.does {
		padding-right: 0;
		text-align: right;
		white-space: nowrap;
	}
	.does button {
		padding: 0.15rem 0.55rem;
		font-size: 0.8rem;
	}
	ul {
		margin: 0;
		padding-left: 1.2rem;
		overflow-wrap: anywhere;
	}
	.late {
		color: var(--warn);
	}
	.badge.late {
		border-color: var(--warn);
	}
</style>
