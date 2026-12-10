import "@testing-library/jest-dom";

window.scrollTo = () => {};
// As when a browser blocks the new tab: the trip to GitHub goes through the page under test.
window.open = () => null;
