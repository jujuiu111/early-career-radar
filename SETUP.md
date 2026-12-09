# Run Early Career Radar on GitHub

## Enable the hourly scan

1. Open the MVP pull request, wait for its **test** check, and merge it into **main**.
2. Open the repository’s **Actions** tab. If GitHub shows **Enable workflows**, click it. If Actions is disabled in settings, go to **Settings → Actions → General**, choose an Actions policy that permits GitHub’s actions/checkout, and save.
3. In **Actions**, click **Early Career Radar** in the left sidebar. Click **Run workflow**, select **main**, and click the green **Run workflow** button.
4. Refresh the workflow page. Open the new run and expand **Scan public sources** to see which sources responded. Check **Publish README and state together**. Return to **Code → main** and refresh the README to see the results.
5. Go to **Settings → Secrets and variables → Actions → Variables**. Click **New repository variable**, enter **RADAR_ENABLED** as the name and **true** as the value, and click **Add variable**. GitHub queues the scan at 17 minutes past each hour. Scheduled runs can start late.
6. To pause automatic scanning, change **RADAR_ENABLED** to **false**. Manual runs remain available in **Actions**.

The workflow uses GitHub’s built-in token with contents write permission for the scan job. You need zero repository secrets and zero local installation. If **Publish README and state together** fails with a ruleset or protected-branch error, a repository admin must permit the workflow’s write path under **Settings → Rules → Rulesets** or **Settings → Branches**. If a simultaneous edit advances **main**, the push fails safely and the next run starts from the latest state.

## Sources and interpretation

| Source | Access | MVP coverage |
| --- | --- | --- |
| Greenhouse, Lever, Ashby | Public employer job-board APIs | Verified seed boards and compatible ATS boards linked from small Bay Area startup sites |
| YC Work at a Startup | Public Bay Area and company job pages | Published internships, school-year requirements, and source links. Company pages rotate each scan |
| 500 Global | Public portfolio job board | Published listings with a Bay Area location and an in-scope company match |
| Simplify / Pitt CSC, SpeedyApply, Vansh | Public GitHub internship lists | Current entries and application links, matched to in-scope companies |
| Hacker News Who is Hiring | Public Algolia search API | Explicit internship roles in top-level posts in the most recent hiring thread |
| YC OSS | Published community directory API | YC cohorts polled hourly. Discovery rotates through Bay Area companies within the configured team size limit |
| Berkeley URAP | Public official program page | Dated undergraduate research cycles and official application information |
| DOE SULI | Public official program and eligibility pages | Dated research internship cycles with eligibility requirements |
| LinkedIn, Handshake, private communities and paid search | Authorized access or credentials required | Outside the MVP |

Official ATS presence is the listing verification signal. Confirm the detailed requirements and application availability at the source. ATS removals leave the history intact and drop those listings from the active feed. Failed sources can show previous listings for up to 48 hours. Programs require recognizable official date announcements. When the announcement changes format, the source is flagged for review. Check the source for exact deadline times.

Class of 2029 screening uses explicit language and preserves eligibility excerpts. It treats May as the graduation month for stated month boundaries. Ranking uses role, eligibility, technical learning, and location. The first 15 new eligible-to-display results are shown in the README. The complete history is kept in data/state.json. Cross-platform matching uses URLs, ATS IDs, normalized company and title, location, recruiting cycle, and description hashes for minor title changes. Listings with substantially different wording or location formatting may require review.

Keep private application notes, candidate details, and credentials outside this public repository. A separate web dashboard, application tracking, notifications, paid integrations, and broad search are later-phase features.

## Bay Area startup focus

The README shows job listings that name a Bay Area location and come from startups with a reported team size of 50 or fewer. The research and early-career program feed is tracked separately. **Small Bay Area startups to watch** links to accelerator profiles for employers worth watching. Directory hiring signals can cover roles at any seniority. Open internship listings appear in **Bay Area startup openings**. A second table covers a small set of sourced local startups whose team size is unverified. Community listings are linked to their source. When the employer posts the same opening, the employer link takes priority.

The team-size cap is configured by **bay_area_max_team_size**. Directory headcounts can lag current staffing. The structured archive retains prior listings that fall outside the current focus.

The Simplify adapter reads the public Simplify/Pitt CSC GitHub list. Berkeley SkyDeck’s job board currently requires a separate client-side integration, and other job platforms need an accessible public feed or authorized API.

## Add sources in the browser

1. In **Code**, open [config/sources.json](config/sources.json) and click the pencil icon.
2. Add an entry to **boards** with **kind** (greenhouse, lever, or ashby), the organization’s public board **slug**, and its display name as **company**. For https://jobs.ashbyhq.com/example, the slug is **example**. Include a sourced team **size**, company **location**, and **profile** URL. Use the same company name when adding multiple boards for the same employer.
3. To add or replace a YC cohort, update **directories** with a published batch JSON URL using the same schema. Keep the source list small to preserve the runtime budget.
4. Click **Commit changes**, open a pull request, and merge after it passes. Run a manual scan to confirm the new source appears in the logs.

## Cost

The scanner uses Python’s standard library and free public sources. Standard GitHub-hosted runners are free for public repositories under current GitHub billing rules. A private hourly deployment would use roughly 720–1,440 Linux runner minutes per 30 days at one to two rounded minutes per scan, plus manual runs and checks. The workflow has a two-minute job timeout and the scanner has an 80-second time budget. The workflow serializes scans and later runs retry failed sources.

[GitHub Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions) · [Scheduled workflows](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule) · [YC OSS API](https://github.com/yc-oss/api)
