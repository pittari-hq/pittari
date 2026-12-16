import "@testing-library/jest-dom";

// A test of the dev server's own code runs without a page.
if (typeof window !== "undefined") window.scrollTo = () => {};
