// Deliberately broken, and .tsx so the jsx assertion is exercised too.
export const Label = (props: { n: number }) => <span>{props.n.toUpperCase()}</span>;
