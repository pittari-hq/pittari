/** Installs the CLI and runs it. With no arguments, `pittari` gives a quote for the sessions on this computer. */
export const INSTALL_COMMAND = "npm install -g pittari && pittari";

/** The same, handed to a coding agent. Run this way the CLI asks nothing and uploads nothing. */
export const AGENT_PROMPT =
  "If needed, install pittari with `npm install -g pittari`. Run `pittari quote --no-upload` and show me the table it prints.";
