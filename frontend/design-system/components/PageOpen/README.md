# PageOpen

从按下的那一处长成新的一页，再缩回那一处。进课程、进测验都用它；函数是 `openPage` 和 `closePage`。参考页，不是组件。

- **用在**：点一行进它的详情，点一个按钮进整页的事，做完会回来。
- **不用在**：导航里平级的几页（用 `PageStage`）、不离开这一页的测验和对话（用 `Surface`）、学完一章（用 `wavePage`）。

```js
// 进去：那一行长成整页，行里的名称走到新页的标题上
OneTree.openPage({
  from: row,
  title: row.querySelector("b"),
  swap: () => ReactDOM.flushSync(() => setCourse(course)),
});
// 回来：换回列表以后再找那一行，整页缩回它身上
OneTree.closePage({
  to: () => document.querySelector(`main [data-course="${id}"]`),
  title: () => document.querySelector(`main [data-course="${id}"] b`),
  swap: () => ReactDOM.flushSync(() => setCourse(null)),
});
```

| 参数 | 说明 |
| --- | --- |
| `from` | 从哪里长出来。不写就用刚才按下的控件 |
| `to` | 缩回哪里，写成函数：换回旧页以后才找得到。找不到时直接换页 |
| `title` | 两页都有的那个名称。它一路走过去，中间不断开；两页的文字要一样，新页的写在 `<h1>` 里。没有就不写 |
| `swap` | 同步换好内容 |
| `page` | 返回整页内容的函数，默认找 `<main>` |

- 走到一半再反过来，从当时的大小接着走。
- 滚动位置自己记：进去从顶上开始，回来停在原来的地方。
- 焦点进去时在新页的 `<h1>` 上，回来时在那一行上。
- `.site-nav` 不动，一直看得见。底色写在 `body` 上，光用 `<main data-light>`。
- 减少动效、设备较弱时只有很短的淡入。
