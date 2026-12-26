/* A granny-square crochet motif drawn as stitched rounds. The same drawing is used on the cover
   (it stitches itself once) and on the login page (still). */
function grannySquare(svg, { rounds = 5, animate = false } = {}) {
  const NS = "http://www.w3.org/2000/svg";
  const yarn = ["var(--thread)", "var(--marigold)", "var(--stitch)", "var(--ink-2)"];
  const bump = 12;
  svg.setAttribute("viewBox", "-150 -150 300 300");

  const make = (tag, attrs) => {
    const node = document.createElementNS(NS, tag);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    return node;
  };

  // the little magic ring in the middle
  svg.append(make("circle", { r: 9, class: "m-ring", fill: "none", style: "stroke:var(--marigold)" }));

  for (let round = 1; round <= rounds; round += 1) {
    const half = 12 + round * 23;
    const per = round + 2; // shell clusters along each side
    const corners = [[-half, -half], [half, -half], [half, half], [-half, half]];
    const outward = [[0, -1], [1, 0], [0, 1], [-1, 0]];
    let d = `M ${-half} ${-half}`;
    corners.forEach(([x0, y0], side) => {
      const [x1, y1] = corners[(side + 1) % 4];
      const [ox, oy] = outward[side];
      for (let i = 0; i < per; i += 1) {
        const a = (i + 0.5) / per;
        const b = (i + 1) / per;
        const cx = x0 + (x1 - x0) * a + ox * bump;
        const cy = y0 + (y1 - y0) * a + oy * bump;
        d += ` Q ${cx.toFixed(1)} ${cy.toFixed(1)} ${(x0 + (x1 - x0) * b).toFixed(1)} ${(y0 + (y1 - y0) * b).toFixed(1)}`;
      }
    });
    d += " Z";

    const colour = yarn[(round - 1) % yarn.length];
    const group = make("g", { class: "m-round", style: `--delay:${(round * 0.5).toFixed(2)}s` });
    group.append(
      make("path", { d, class: "m-yarn", pathLength: 1, style: `stroke:${colour}` }),
      make("path", { d, class: "m-ply" }),
    );
    if (!animate) group.classList.add("still");
    svg.append(group);
  }
}
