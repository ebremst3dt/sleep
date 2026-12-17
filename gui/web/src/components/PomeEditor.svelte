<script lang="ts" generics="Answer extends { problems: NotationProblem[] }">
	import { untrack } from 'svelte';
	import { names } from '../lib/names.svelte';
	import type { NotationProblem } from '../lib/types';

	// A text in Pome notation, which is checked while it is written.
	let {
		label,
		placeholder,
		rows,
		focused = false,
		check,
		written = $bindable(),
		answer = $bindable()
	}: {
		label: string;
		placeholder: string;
		rows: number;
		focused?: boolean; // from the start, at the end of the text
		check: (written: string) => Promise<Answer>;
		written: string;
		answer: Answer | null; // to the last check. null = there is none yet.
	} = $props();

	function focus(textarea: HTMLTextAreaElement) {
		if (!focused) return;
		// After a dialog that it is in has opened, because that moves the focus.
		queueMicrotask(() => {
			textarea.focus();
			textarea.setSelectionRange(written.length, written.length);
		});
	}

	const PAUSE = 350; // milliseconds without a key press before it is checked

	let scrolled = $state(0);
	const problems = $derived(answer?.problems ?? []);
	const lines = $derived(Math.max(written.split('\n').length, 1));
	const wrong = (line: number) =>
		problems
			.filter((problem) => problem.line === line)
			.map(({ message }) => names.showIn(message))
			.join('\n');

	$effect(() => {
		const now = written;
		if (!now.trim()) {
			answer = null;
			return;
		}
		let latest = true; // not when something more is written before the answer comes
		const timer = setTimeout(async () => {
			// When it cannot be checked, the button under it says why.
			const found = await check(now).catch(() => null);
			if (latest) answer = found;
		}, PAUSE);
		return () => {
			latest = false;
			clearTimeout(timer);
		};
	});
	const untracked = (textarea: HTMLTextAreaElement) => untrack(() => focus(textarea));
</script>

<div class="editor mono">
	<div class="numbers" aria-hidden="true">
		<div style:transform="translateY({-scrolled}px)">
			{#each { length: lines }, index (index)}
				{@const message = wrong(index + 1)}
				<div class:wrong={message} title={message || undefined}>{index + 1}</div>
			{/each}
		</div>
	</div>
	<textarea
		{rows}
		{placeholder}
		wrap="off"
		spellcheck="false"
		autocapitalize="off"
		aria-label={label}
		aria-invalid={problems.length > 0}
		bind:value={written}
		{@attach untracked}
		onscroll={({ currentTarget }) => (scrolled = currentTarget.scrollTop)}
	></textarea>
</div>
<ul aria-label="What is wrong in the text" aria-live="polite" class:empty={!problems.length}>
	{#each problems as { line, message }, index (index)}
		<li><span class="mono late">line {line}</span> {names.showIn(message)}</li>
	{/each}
</ul>

<style>
	.editor {
		display: flex;
		--line: 1.35rem;
	}
	textarea {
		flex: 1;
		min-width: 0;
		line-height: var(--line);
		padding: 0.5rem 0.6rem;
		border-radius: 0 var(--radius) var(--radius) 0;
		resize: vertical;
	}
	.numbers {
		position: relative;
		width: 2.6rem;
		overflow: hidden;
		border: 1px solid var(--border);
		border-right: 0;
		border-radius: var(--radius) 0 0 var(--radius);
		color: var(--text-dim);
		font-size: 0.8rem;
		line-height: var(--line);
		text-align: right;
	}
	/* not part of the height, which is the text's */
	.numbers > div {
		position: absolute;
		inset: 0.5rem 0 auto;
	}
	.numbers > div > div {
		height: var(--line);
		padding-right: 0.5rem;
	}
	.wrong {
		background: var(--warn);
		color: var(--bg);
		font-weight: 700;
	}
	ul {
		margin: 0;
		padding-left: 1.2rem;
		font-size: 0.88rem;
		overflow-wrap: anywhere;
	}
	.empty {
		display: none;
	}
	.late {
		color: var(--warn);
	}
</style>
