Style rules for the presentation Agent 2 makes. Agent 2 reads the KPIs for a query_id from Supabase, picks 3 to 5, and the renderer turns them into a PDF using this file. The PDF is reviewed at Gate 2 before anything is sent. Readers are investors, so the slides must be clear, plain and easy to trust.

1. Colors
Use only these six colors.

Name
Hex
Use for
Black
#151515
Title slide background, slide titles, body text
White
#F7F7F5
Background of all other slides, text on the title slide
Gold
#7E621A
KPI big number, small label above each title
Bright gold
#B8922A
The one highlighted bar or point in a chart
Sand
#CFC9BA
All other bars and lines, table lines
Dark Gray
#4A4A4A
Subtitles, chart labels, footer, sources

2. Fonts
Use
Font
Headings and all numbers
JetBrains Mono, Bold
Body text
IBM Plex Sans, Regular and SemiBold


Backup if a font will not load: Courier New for headings, Arial for body.
3. Text sizes
Text
Size
Title slide heading
36 pt
Slide title
32 pt
KPI big number
48 pt
Body text
15 pt
Chart labels
12 pt
Label above title
10 pt
Footer and sources
9 pt

4. Slide layout
Page: 16:9, 13.33 x 7.5 in. Margins 0.6 in on the sides, 0.5 in top and bottom. Footer on every slide except the first: "Purdue Pioneers" on the left, slide number on the right.

Slide 1: Title

Black background, White text, centered
Short title for the query (8 words or fewer)
The query exactly as the user asked it
The date, written as "November 30, 2026"

Slides 2 to 6: One KPI per slide (3 to 5 slides)

Label above the title: DATA
Title: the takeaway as a sentence, for example "Applications rose 5 percent in 2025"
Left: the big number with its unit, and the KPI name under it
Right: one chart
Bottom: one sentence explaining the number (25 words or fewer)
Footer: the source

Last slide: Summary and sources

Label above the title: SUMMARY
Title: "What the data says"
Table with one row per KPI: name, value, unit, source
Under the table: the list of source links

Total: 5 to 7 slides.
5. Charts
Bar chart by default. Line chart only for values over time.
No pie, donut, 3D or stacked charts.
All bars Sand. The one that matters most (usually the latest year) is Bright gold.
Label both axes with units and put the value on top of each bar.
Bars start at zero.
No gridlines, shadows, gradients or borders.
At most 8 bars. If there are more, show the top 8.
Write big numbers as K, M or B (4.2M, not 4,200,000).
6. Style references
Copy the feel, not the colors or logos.

Apple: one idea per slide, few words, lots of empty space, one big number.
Amazon: plain words and real numbers. Write "grew 12 percent", not "grew a lot".
7. Restrictions
Things a person would know without being told, but an agent needs written down.

No emojis.
No symbols or icons (arrows, checkmarks, stars, triangles). Use words instead. Only $ and % are allowed, as units.
No exclamation marks.
No Markdown showing on slides (**, #, |).
No placeholder text ("Lorem ipsum", "TBD", "[insert]").
No hype words (amazing, huge, game-changing, significantly).
No "I", "we" or "you".
No colors or fonts other than the ones above. No red or green for bad or good numbers; say it in words.
No pictures, clip art or decorative shapes.
No extra slides (no agenda, "thank you" or "questions" slide).
Never invent a number. Every number comes from the kpis table for this query_id.
Every number has a unit and a source.
Never show internal details: query_id, database IDs, tool names, or reviewer notes.
Nothing overlaps and nothing is cut off at the edge. If text does not fit, use fewer words.
