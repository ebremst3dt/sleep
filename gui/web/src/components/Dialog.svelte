<script lang="ts">
	import type { Snippet } from 'svelte';

	interface Props {
		title: string;
		onclose: () => void;
		children: Snippet;
		buttons?: Snippet; // next to the one that closes it
		close?: string; // what that one says
	}
	let { title, onclose, children, buttons, close = 'Close' }: Props = $props();
	const open = (dialog: HTMLDialogElement) => dialog.showModal();
</script>

<dialog class="card" aria-label={title} {@attach open} {onclose}>
	<h1>{title}</h1>
	<div class="content">{@render children()}</div>
	<div class="buttons">
		{@render buttons?.()}
		<!-- svelte-ignore a11y_autofocus -->
		<button autofocus onclick={onclose}>{close}</button>
	</div>
</dialog>

<style>
	dialog {
		width: min(52rem, calc(100vw - 2rem));
		max-height: 85vh;
		color: var(--text);
	}
	dialog[open] {
		display: flex;
		flex-direction: column;
		gap: 0.75rem;
	}
	dialog::backdrop {
		background: rgba(0, 0, 0, 0.6);
	}
	h1 {
		margin: 0;
		font-size: 1.15rem;
	}
	.content {
		display: flex;
		flex-direction: column;
		gap: 0.75rem;
		overflow: auto;
		scrollbar-width: thin;
		scrollbar-color: var(--border-strong) transparent;
	}
	.buttons {
		display: flex;
		gap: 0.5rem;
	}
</style>
