---
name: dogfood
description: "Exploratory QA of web apps: find bugs, evidence, reports."
version: 1.0.0
author: Teknium (teknium1), hgnull
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [qa, testing, browser, web, dogfood]
    related_skills: []
---

# Dogfood: Systematic Web Application QA Testing

## Overview

This skill guides you through systematic exploratory QA testing of web applications with `browser_exec`. You will navigate the application, interact with elements, capture evidence of issues, and produce a structured bug report.

## Prerequisites

- Enable the `browser` toolset and use `browser_exec` in an authorized test environment.
- Confirm the target URL and scope with the user.
- Use only the listed browser actions with literal arguments. The tab persists across calls. Replace the sample URLs and selectors below with values from the approved test.

**Unavailable checks** include console-error collection, accessibility-tree inspection, scripted keyboard navigation and arbitrary page scripts. Mark these checks **unavailable** in the report. Record any results from a separately authorized diagnostic workflow with their source. A screenshot or a successful navigation cannot establish that a page is free of console errors or accessible.

## Inputs

The user provides:
1. **Target URL** — the entry point for testing
2. **Scope** — what areas/features to focus on (or "full site" for comprehensive testing)
3. **Output directory** (optional) — where to save screenshots and the report (default: `./dogfood-output`)

## Workflow

Follow this 5-phase systematic workflow:

### Phase 1: Plan

1. Create the output directory structure:
   ```
   {output_dir}/
   ├── screenshots/       # Evidence screenshots
   └── report.md          # Final report (generated in Phase 5)
   ```
2. Identify the testing scope based on user input.
3. Build a rough sitemap by planning which pages and features to test:
   - Landing/home page
   - Navigation links (header, footer, sidebar)
   - Key user flows (sign up, login, search, checkout, etc.)
   - Forms and interactive elements
   - Edge cases (empty states, error pages, 404s)

### Phase 2: Explore

1. **Open the page.** Start in a new tab. Use `goto_url` for later navigation in the same tab.

   ```python
   new_tab("https://example.com/page")
   wait_for_load()
   print(page_info())
   capture_screenshot()
   ```

2. **Inspect visible content.** Compare the screenshot and the text of known elements against the expected result. Record clipping, broken elements and visible error messages. If you cannot inspect the image, mark visual review unavailable.

3. **Exercise one behavior at a time.** Use known selectors or coordinates from the screenshot. Test form validation with valid, invalid and empty input using disposable test data. Only submit forms within the approved scope.

   ```python
   wait_for_element("input[name=email]")
   fill_input("input[name=email]", "invalid")
   click("#submit")
   print(text("main"))
   capture_screenshot()
   ```

4. **Compare the result with expectations.** Check the URL, page text and visual state after each action. Scroll to inspect content below the fold. Revisit a known URL to restart a flow. Leave checks that require browser history or keyboard commands marked unavailable.

### Phase 3: Collect Evidence

For every issue found:

1. **Take a screenshot** showing the issue: `capture_screenshot()` prints the saved path. Copy it to `{output_dir}/screenshots/` under a descriptive name (e.g. `issue-03-broken-login.png`) — you will reference it in the report.

2. **Record the details**:
   - URL where the issue occurs
   - Steps to reproduce
   - Expected behavior
   - Actual behavior
   - Source of any separately collected diagnostic evidence
   - Screenshot path

3. **Classify the issue** using the issue taxonomy (see `references/issue-taxonomy.md`):
   - Severity: Critical / High / Medium / Low
   - Category: Functional / Visual / Accessibility / Console / UX / Content

### Phase 4: Categorize

1. Review all collected issues.
2. De-duplicate — merge issues that are the same bug manifesting in different places.
3. Assign final severity and category to each issue.
4. Sort by severity (Critical first, then High, Medium, Low).
5. Count issues by severity and category for the executive summary.

### Phase 5: Report

Generate the final report using the template at `templates/dogfood-report-template.md`.

The report must include:
1. **Executive summary** with total issue count, breakdown by severity, and testing scope
2. **Per-issue sections** with:
   - Issue number and title
   - Severity and category badges
   - URL where observed
   - Description of the issue
   - Steps to reproduce
   - Expected vs actual behavior
   - Screenshot references (use `MEDIA:<screenshot_path>` for inline images)
   - Diagnostic coverage and any evidence from an authorized external check
3. **Summary table** of all issues
4. **Testing notes** — what was tested, what was not, any blockers

Save the report to `{output_dir}/report.md`.

## Tools Reference

| Action | `browser_exec` example |
|------|---------|
| Navigate | `goto_url("https://example.com/page")` followed by `wait_for_load()` |
| Page state | `print(page_info())` |
| Read visible text | `print(text("main"))` |
| Click | `click("#submit")` or `click_at_xy(160, 240)` |
| Type | `fill_input("#search", "sample")` |
| Scroll | `scroll(250, 300, 600)` |
| Screenshot | `capture_screenshot()` |

## Tips

- Use one screenshot per batch so each result captures a distinct state.
- **Test with both valid and invalid inputs** — form validation bugs are common.
- **Scroll through long pages** — content below the fold may have rendering issues.
- **Test navigation flows** — click through multi-step processes end-to-end.
- **Check responsive behavior** by noting any layout issues visible in screenshots.
- **Don't forget edge cases**: empty states, very long text, special characters, rapid clicking.
- When reporting screenshots to the user, include `MEDIA:<screenshot_path>` so they can see the evidence inline.
