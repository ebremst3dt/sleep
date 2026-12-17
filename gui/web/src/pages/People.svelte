<script lang="ts">
	import RolePicker from '../components/RolePicker.svelte';
	import { getRoles, tieRoles } from '../lib/api';
	import { clusters } from '../lib/clusters.svelte';
	import { names } from '../lib/names.svelte';
	import { granters } from '../lib/granters.svelte';
	import { people } from '../lib/people.svelte';
	import { describe, lastDay, reachedFrom } from '../lib/roles';
	import { href } from '../lib/router.svelte';
	import { text } from '../lib/session.svelte';
	import type { OwnRole, Person, Role } from '../lib/types';

	// Of every cluster. null = not loaded yet.
	let roles = $state.raw<Role[] | null>(null);
	let search = $state('');
	let busy = $state(false);
	let error = $state('');

	async function load() {
		try {
			const [found] = await Promise.all([
				Promise.all(clusters.all.map(({ name }) => getRoles(name))),
				people.refresh()
			]);
			roles = found.flat();
		} catch (failure) {
			error = text(failure);
		}
	}
	$effect(() => void load());

	const free = $derived(
		(roles ?? [])
			.filter((role) => role.login && !people.of(role.name))
			.map((role) => role.name)
	);
	const exists = (own: OwnRole) => !roles || roles.some((role) => role.name === own.role);
	const shown = $derived(
		(people.all ?? []).filter((person) =>
			[person.name, person.id, ...person.roles.map(({ role }) => names.show(role))]
				.join(' ')
				.toLowerCase()
				.includes(search.trim().toLowerCase())
		)
	);

	async function tie(person: Person, now: OwnRole[]) {
		busy = true;
		error = '';
		try {
			await tieRoles(person.id, now);
		} catch (failure) {
			error = names.showIn(text(failure));
		}
		try {
			await Promise.all([people.refresh(), granters.refresh()]);
		} catch (failure) {
			error = text(failure);
		}
		busy = false;
	}
	function add(person: Person, role: string) {
		const cluster = clusters.of(role)?.name;
		if (cluster) void tie(person, [...person.roles, { cluster, role }]);
	}

	let open = $state<string[]>([]); // Person.id of those whose access is shown
	const toggle = (id: string) =>
		(open = open.includes(id) ? open.filter((each) => each !== id) : [...open, id]);
	function clicked(event: MouseEvent, id: string) {
		// Not when they choose something in the row, or mark text to copy it.
		const on = event.target as Element;
		if (on.closest('a, button, .add') || getSelection()?.toString()) return;
		toggle(id);
	}

	const time = (iso: string) =>
		new Date(iso).toLocaleString('sv-SE', { dateStyle: 'short', timeStyle: 'short' });
</script>

{#snippet access(person: Person)}
	{@const reached = person.roles.flatMap((own) => reachedFrom(roles ?? [], own.role))}
	{#if !roles}
		<p class="muted">{error ? 'The roles could not be loaded.' : 'Loading…'}</p>
	{:else if reached.length}
		<table>
			<thead>
				<tr><th>Has access to</th><th>Through</th><th>Last day</th></tr>
			</thead>
			<tbody>
				{#each reached as { role, through, until } (`${through[0]} ${role}`)}
					<tr>
						<td>
							<a class="mono" href={href('roles', role)} title={describe(roles, role)}
								>{names.show(role)}</a
							>
						</td>
						<td class="mono muted through">
							{through.map((each, index) => (index ? names.short(each) : names.show(each))).join(' → ')}
						</td>
						<td>{until ? lastDay(until) : ''}</td>
					</tr>
				{/each}
			</tbody>
		</table>
	{:else}
		<p class="muted">No access.</p>
	{/if}
{/snippet}

<div class="top">
	<h1>People</h1>
	<input
		type="search"
		data-search
		placeholder="Search person or role…"
		aria-label="Search people"
		bind:value={search}
	/>
</div>

{#if error}<p class="notice warn" role="alert">{error}</p>{/if}

<div class="card pane">
	{#if people.all}
		{#if shown.length}
			<table>
				<thead>
					<tr><th>Name</th><th>ID</th><th>First login</th><th>Last login</th><th>Roles</th><th></th></tr>
				</thead>
				<tbody>
					{#each shown as person (person.id)}
						<!-- The button in it does the same, for the keyboard and a screen reader. -->
						<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_noninteractive_element_interactions -->
						<tr class="person" onclick={(event) => clicked(event, person.id)}>
							<td>
								<button
									class="open"
									aria-expanded={open.includes(person.id)}
									aria-label="Access of {person.name}"
									onclick={() => toggle(person.id)}>{open.includes(person.id) ? '▾' : '▸'}</button
								>
								{person.name === person.id ? '' : person.name}
							</td>
							<td class="mono">{person.id}</td>
							{#each [person.first_login, person.last_login] as login, index (index)}
								<td class:muted={!login}>{login ? time(login) : 'never'}</td>
							{/each}
							<td class="roles">
								{#each person.roles as own (own.role)}
									<span class="own">
										<a
											class="mono"
											class:gone={!exists(own)}
											title={own.role}
											href={href('roles', own.role)}>{names.show(own.role)}</a
										>
										{#if !exists(own)}<span class="small late">no longer declared</span>{/if}
										<button
											disabled={busy}
											title="Not theirs"
											aria-label="{names.show(own.role)} is not theirs"
											onclick={() => tie(person, person.roles.filter((each) => each !== own))}
											>✕</button
										>
									</span>
								{/each}
							</td>
							<td class="add">
								<RolePicker
									label="Add a role"
									options={free}
									onpick={(role) => add(person, role)}
								/>
							</td>
						</tr>
						{#if open.includes(person.id)}
							<tr>
								<td class="access" colspan="6">{@render access(person)}</td>
							</tr>
						{/if}
					{/each}
				</tbody>
			</table>
		{:else}
			<p class="muted">Nobody matches.</p>
		{/if}
	{:else if !error}
		<p class="muted">Loading…</p>
	{/if}
</div>

<style>
	p {
		margin: 0;
	}
	.top {
		display: flex;
		flex-wrap: wrap;
		align-items: flex-start;
		justify-content: space-between;
		gap: 1rem;
		min-height: 33px;
		margin-bottom: 1rem;
	}
	.top input {
		flex: 0 1 24rem;
		height: 33px;
	}
	.notice {
		margin-bottom: 1rem;
	}
	.pane {
		padding-top: 0;
	}
	.pane > p {
		padding-top: 1rem;
	}
	table {
		width: 100%;
		border-collapse: collapse;
		font-size: 0.88rem;
	}
	th {
		position: sticky;
		top: 0;
		z-index: 1;
		padding-top: 1rem;
		background: var(--bg-elev);
		text-align: left;
		font-size: 0.75rem;
		font-weight: 600;
		color: var(--text-dim);
	}
	th,
	td {
		padding: 0.5rem 1.25rem 0.5rem 0;
		border-bottom: 1px solid var(--border);
	}
	td:not(.roles) {
		white-space: nowrap;
	}
	.roles {
		width: 100%;
	}
	.person {
		cursor: pointer;
	}
	.person:hover {
		background: var(--bg-elev-2);
	}
	.open {
		border: 0;
		background: transparent;
		color: var(--text-dim);
		padding: 0.05rem 0.4rem 0.05rem 0;
	}
	.access {
		padding: 0.25rem 0 1rem 1.2rem;
	}
	.access table {
		width: auto;
		font-size: 0.82rem;
	}
	.access th {
		position: static;
		padding-top: 0.4rem;
	}
	.access th,
	.access td {
		padding-block: 0.3rem;
		padding-right: 2.5rem;
	}
	.access tr:last-child td {
		border-bottom: 0;
	}
	.access .through {
		white-space: normal;
	}
	.own {
		display: inline-flex;
		align-items: center;
		gap: 0.3rem;
		margin: 0.15rem 0.35rem 0.15rem 0;
		padding: 0.1rem 0.2rem 0.1rem 0.6rem;
		border: 1px solid var(--border-strong);
		border-radius: 6px;
	}
	.own button {
		border: 0;
		background: transparent;
		color: var(--text-dim);
		padding: 0.05rem 0.4rem;
	}
	.own button:hover:not(:disabled) {
		color: var(--warn);
	}
	.gone {
		text-decoration: line-through;
	}
	.late {
		color: var(--warn);
	}
	.add {
		min-width: 14rem;
		padding-right: 0;
	}
</style>
