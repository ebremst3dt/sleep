<script lang="ts">
	import { keys } from '../lib/keys.svelte';
	import { session } from '../lib/session.svelte';
</script>

<footer>
	{#if session.devUsers.length}
		<div class="dev">
			<label for="act-as">dev · act as</label>
			<!-- left again after a choice, so that the keys work -->
			<select
				id="act-as"
				value={session.me?.id}
				onchange={async ({ currentTarget }) => {
					currentTarget.blur();
					await session.actAs(currentTarget.value);
					currentTarget.value = session.me?.id ?? '';
				}}
			>
				{#each session.devUsers as user (user.id)}
					<option value={user.id}>{user.name} {user.admin ? '(admin)' : ''}</option>
				{/each}
			</select>
		</div>
	{/if}
	<div class="keys">
		{#if keys.hasTabs}
			<span><kbd>←</kbd> <kbd>→</kbd> tabs</span>
		{/if}
		{#if keys.stepsThroughRoles}
			<span><kbd>↑</kbd> <kbd>↓</kbd> roles</span>
		{/if}
		{#each keys.shortcuts as { key, label, run } (key)}
			<button onclick={run}><kbd>{key}</kbd> {label}</button>
		{/each}
	</div>
</footer>

<style>
	footer {
		position: fixed;
		inset: auto 0 0;
		z-index: 20;
	}
	.dev,
	.keys {
		display: flex;
		justify-content: center;
		align-items: center;
		border-top: 1px solid var(--border);
	}
	.dev {
		gap: 0.5rem;
		padding: 0.35rem 1rem;
		background: var(--bg-elev);
	}
	label {
		font-size: 0.68rem;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--text-dim);
	}
	.keys {
		gap: 1.1rem;
		padding: 5px 14px;
		background: var(--bg);
		color: var(--text-dim);
		font-family: var(--mono);
		font-size: 11px;
		white-space: nowrap;
	}
	button {
		border: 0;
		padding: 0;
		background: none;
		color: inherit;
		font: inherit;
	}
	button:hover {
		color: var(--text);
	}
	kbd {
		display: inline-block;
		font-family: inherit;
		font-size: 10px;
		line-height: 1.2;
		padding: 1px 5px;
		border: 1px solid var(--border);
		border-bottom-width: 2px;
		border-radius: 4px;
		background: var(--bg-elev-2);
		color: var(--text);
	}
	/* without room there is most likely no keyboard either */
	@media (max-width: 760px) {
		.keys {
			display: none;
		}
	}
</style>
