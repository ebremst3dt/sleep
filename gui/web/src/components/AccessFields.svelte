<script lang="ts">
	import { names } from '../lib/names.svelte';
	import {
		catalogAccess,
		hasEnded,
		join,
		leave,
		effectiveRoles,
		schemaAccess,
		untilOf,
		withoutEnded,
		type Level,
		type SchemaAccess
	} from '../lib/roles';
	import type { Role } from '../lib/types';
	import UntilField from './UntilField.svelte';

	// Each choice adds or removes one of the roles that give access in draft.
	interface Props {
		roles: Role[];
		draft: Role;
		untilFor: (parent: string) => string | null; // the end date of one that is added
		untilFixed: (parent: string) => boolean;
	}
	let { roles, draft = $bindable(), untilFor, untilFixed }: Props = $props();
	const memberOf = $derived(draft.member_of);
	const now = $derived(withoutEnded(roles));

	const schemas = $derived(schemaAccess(roles));
	const catalogs = $derived(catalogAccess(roles));
	const given = $derived(
		new Set([...schemas.flatMap(({ read, write }) => [read, write]), ...catalogs.map((c) => c.create)])
	);
	const parents = $derived(
		memberOf
			.filter((name) => !given.has(name) && !hasEnded(untilOf(draft, name)))
			.map((name) => ({ name, gets: effectiveRoles(now, name) }))
	);

	const list = (found: string[]) => found.map((name) => names.show(name)).join(', ');
	const through = (access: string) =>
		parents.filter(({ gets }) => gets.has(access)).map(({ name }) => name);

	function level({ read, write }: SchemaAccess): Level {
		if (memberOf.includes(write)) return 'write';
		return memberOf.includes(read) ? 'read' : 'none';
	}
	function inherited({ read, write }: SchemaAccess): string {
		const writers = through(write);
		if (writers.length) return `write through ${list(writers)}`;
		const readers = through(read);
		return readers.length ? `read through ${list(readers)}` : '';
	}
	function setLevel({ read, write }: SchemaAccess, to: Level) {
		const rest = leave(leave(draft, read), write);
		const access = to === 'read' ? read : write;
		draft = to === 'none' ? rest : join(rest, access, untilFor(access));
	}
	const setCreate = (create: string, on: boolean) =>
		(draft = on ? join(draft, create, untilFor(create)) : leave(draft, create));
</script>

{#snippet until(access: string, label: string)}
	{#if memberOf.includes(access)}
		<UntilField
			until={untilOf(draft, access)}
			of={label}
			fixed={untilFixed(access)}
			onchange={(to) => (draft = join(draft, access, to))}
		/>
	{/if}
{/snippet}

{#each schemas as schema (schema.read)}
	<div class="row">
		<span class="mono" title="Schema">{schema.label}</span>
		<span class="levels" role="radiogroup" aria-label="Access to {schema.label}">
			{#each ['none', 'read', 'write'] as const as option (option)}
				<label>
					<input
						type="radio"
						name="access-{schema.read}"
						checked={level(schema) === option}
						onchange={() => setLevel(schema, option)}
					/>
					{option}
				</label>
			{/each}
		</span>
		<span class="until">{@render until(level(schema) === 'write' ? schema.write : schema.read, schema.label)}</span>
		<span class="muted small">{inherited(schema)}</span>
	</div>
{/each}
{#each catalogs as { label, create } (create)}
	{@const groupsWith = through(create)}
	<div class="row">
		<span class="mono" title="Catalog">{label}</span>
		<label>
			<input
				type="checkbox"
				aria-label="create own schemas in {label}"
				checked={memberOf.includes(create)}
				onchange={(event) => setCreate(create, event.currentTarget.checked)}
			/>
			create own schemas
		</label>
		<span class="until">{@render until(create, label)}</span>
		<span class="muted small">{groupsWith.length ? `through ${list(groupsWith)}` : ''}</span>
	</div>
{/each}
{#if !schemas.length && !catalogs.length}
	<p class="muted small">No schema or catalog is declared to give access to.</p>
{/if}

<style>
	.row {
		display: grid;
		grid-template-columns: minmax(8rem, 1fr) 12rem 10.5rem;
		gap: 0 0.75rem;
		align-items: center;
		padding: 0.35rem 0;
		border-bottom: 1px solid var(--border);
	}
	.row .mono,
	.row > .small {
		overflow-wrap: anywhere;
	}
	.row > .small {
		grid-column: 1 / -1;
	}
	.until {
		justify-self: end;
	}
	.levels {
		display: flex;
		gap: 0.9rem;
	}
	label {
		display: inline-flex;
		align-items: center;
		gap: 0.3rem;
		font-size: 0.85rem;
	}
	p {
		margin: 0;
	}
	@media (max-width: 1000px) {
		.row {
			grid-template-columns: 1fr;
		}
		.until {
			justify-self: start;
		}
	}
</style>
