import type {
	AddedToCart,
	CartChanges,
	AuditFilter,
	AuditPage,
	Change,
	Chosen,
	Decision,
	Difference,
	GuiConfig,
	OwnRole,
	ShownGranters,
	Person,
	Platform,
	Role,
	RoleRequest,
	Snapshots,
	User,
	Wanted
} from './types';

export class ApiError extends Error {
	constructor(
		readonly status: number, // 0 = no answer at all
		message: string
	) {
		super(message);
	}
}

// What says who is asking: the token, or the dev user. Set by the session.
let identity: () => Record<string, string> = () => ({});
export function setIdentity(headers: () => Record<string, string>) {
	identity = headers;
}

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
	const response = await send(method, path, body);
	return response.status === 204 ? (undefined as T) : await response.json();
}

async function send(method: string, path: string, body?: unknown): Promise<Response> {
	const headers = identity();
	if (body !== undefined) headers['Content-Type'] = 'application/json';
	let response: Response;
	try {
		response = await fetch(`/api${path}`, {
			method,
			headers,
			body: body === undefined ? undefined : JSON.stringify(body)
		});
	} catch {
		throw new ApiError(0, 'the server did not answer');
	}
	if (!response.ok) throw new ApiError(response.status, await message(response));
	return response;
}

async function message(response: Response): Promise<string> {
	try {
		const { detail } = await response.json();
		if (Array.isArray(detail)) return detail.map((each) => each.msg).join('; ');
		if (typeof detail === 'string') return detail;
	} catch {
		// not JSON, such as an error page from a proxy
	}
	return `the server answered with status ${response.status}`;
}

const clusterPath = (cluster: string) => `/clusters/${encodeURIComponent(cluster)}`;
const rolesPath = (cluster: string) => `${clusterPath(cluster)}/roles`;
const rolePath = (cluster: string, name: string) =>
	`${rolesPath(cluster)}/${encodeURIComponent(name)}`;

export const getConfig = () => call<GuiConfig>('GET', '/config');
// Records it, also when the login has run out.
export const signOut = (idle: boolean) => call<void>('POST', '/sign-out', { idle });
export const getMe = () => call<User>('GET', '/me');
export const getPlatform = () => call<Platform>('GET', '/platform');
export const getRoles = (cluster: string) => call<Role[]>('GET', rolesPath(cluster));
export const saveRole = (cluster: string, role: Role) =>
	call<Role>('PUT', rolePath(cluster, role.name), role);
export const deleteRole = (cluster: string, name: string) =>
	call<void>('DELETE', rolePath(cluster, name));

export const getCart = () => call<Change[]>('GET', '/cart');
// What the cart has about the role becomes these changes. Answers with the cart.
export const putInCart = (cluster: string, role: string, changes: Wanted[]) =>
	call<Change[]>(
		'PUT',
		`${clusterPath(cluster)}/cart/roles/${encodeURIComponent(role)}`,
		changes
	);
// In Pome notation. Nothing is added when there are problems in the text.
export const addPomeToCart = (written: string) =>
	call<AddedToCart>('POST', '/cart/pome', { text: written });
export const checkPomeForCart = (written: string) =>
	call<CartChanges>('POST', '/cart/pome/check', { text: written });
export const removeFromCart = (change: number) => call<Change[]>('DELETE', `/cart/${change}`);
export const submitCart = (title: string, motivation: string) =>
	call<void>('POST', '/cart/submit', { title, motivation });
export const getRequests = () => call<RoleRequest[]>('GET', '/requests');
export const decide = (request: number, decision: Decision) =>
	call<void>('POST', `/requests/${request}/decision`, decision);

// Their own request. toCart: what is not decided goes back to the cart.
export const withdraw = (request: number, toCart: boolean) =>
	call<void>('POST', `/requests/${request}/withdraw`, { to_cart: toCart });

export const getPeople = () => call<Person[]>('GET', '/people');
export const tieRoles = (person: string, roles: OwnRole[]) =>
	call<void>('PUT', `/people/${encodeURIComponent(person)}/roles`, roles);

export const getGranters = () => call<ShownGranters>('GET', '/granters');
// These become the ones who decide the members of the role.
export const putGranters = (
	cluster: string,
	role: string,
	granters: { granter: string; until: string }[]
) => call<void>('PUT', `${rolePath(cluster, role)}/granters`, granters);
const memberPath = (cluster: string, role: string, member: string) =>
	`${rolePath(cluster, role)}/members/${encodeURIComponent(member)}`;
export const putMember = (cluster: string, role: string, member: string, until: string) =>
	call<void>('PUT', memberPath(cluster, role, member), { until });
export const removeMember = (cluster: string, role: string, member: string) =>
	call<void>('DELETE', memberPath(cluster, role, member));

export const getSnapshots = () => call<Snapshots>('GET', '/snapshots');
export const takeSnapshot = () => call<void>('POST', '/snapshots');
// In Pome notation: a snapshot, or what is declared now in one cluster or all.
export const getPome = async (from: { snapshot?: number; cluster?: string }) => {
	const chosen = from.snapshot
		? `?snapshot=${from.snapshot}`
		: from.cluster
			? `?cluster=${encodeURIComponent(from.cluster)}`
			: '';
	return (await send('GET', `/pome${chosen}`)).text();
};
export const comparePome = (chosen: Chosen) =>
	call<Difference>('POST', '/pome/compare', chosen);
// Answers with what could not be saved.
export const applyPome = (chosen: Chosen) => call<string[]>('POST', '/pome/apply', chosen);

function query(chosen: AuditFilter): URLSearchParams {
	const found = new URLSearchParams();
	for (const [name, value] of Object.entries(chosen)) if (value) found.set(name, value);
	return found;
}
export const getAudit = (chosen: AuditFilter, limit: number) =>
	call<AuditPage>('GET', `/audit?${query(chosen)}&limit=${limit}`);
export const downloadAudit = async (chosen: AuditFilter) =>
	(await send('GET', `/audit.csv?${query(chosen)}`)).blob();
