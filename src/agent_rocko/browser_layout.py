"""Bounded, read-only layout inspection adapted from TQ browser_tools."""
LAYOUT_INSPECT_JS = r"""({selectors, maxMatches}) => {
  const keys = ['display','position','boxSizing','gridTemplateColumns','gridTemplateRows',
    'gridColumn','gridRow','width','minWidth','maxWidth','height','minHeight','maxHeight',
    'overflow','overflowX','overflowY','overflowWrap','wordBreak','whiteSpace',
    'fontSize','lineHeight','padding','margin','gap','alignSelf','justifySelf'];
  const round = n => Number.isFinite(n) ? Math.round(n * 100) / 100 : null;
  const results = selectors.map(selector => {
    try {
      const matches = document.querySelectorAll(selector);
      const elements = [];
      for (let i=0; i<Math.min(matches.length,maxMatches); i++) {
        const node = matches[i], rect = node.getBoundingClientRect(), style = getComputedStyle(node);
        elements.push({tag:node.tagName.toLowerCase(), id:node.id.slice(0,160),
          rect:Object.fromEntries(['x','y','width','height','top','right','bottom','left'].map(k=>[k,round(rect[k])])),
          computed:Object.fromEntries(keys.map(k=>[k,String(style[k] || '').slice(0,256)]))});
      }
      return {selector,match_count:matches.length,truncated:matches.length>maxMatches,elements};
    } catch (_) {
      return {selector,match_count:0,truncated:false,elements:[],error:'Invalid or unsupported CSS selector'};
    }
  });
  return {viewport:{width:innerWidth,height:innerHeight,device_scale_factor:devicePixelRatio},
    results,untrusted_page_content:true};
}"""


def normalize_selectors(value):
    if (not isinstance(value, (list, tuple)) or not 1 <= len(value) <= 12
            or any(not isinstance(item, str) or not item.strip() or len(item) > 256 for item in value)):
        raise ValueError("Use 1–12 nonempty CSS selectors of at most 256 characters each")
    return list(dict.fromkeys(item.strip() for item in value))
