(function () {
  "use strict";

  // Translated strings arrive as data-msg-* attributes on this script's tag.
  var script = document.currentScript;

  // Wikidata's documented description limit. Change here if Scout configures another.
  var DESCRIPTION_MAX_LENGTH = 250;

  // Returns a translated message, replacing $1, $2... with the extra arguments.
  function message(name) {
    var params = Array.prototype.slice.call(arguments, 1);
    var text = script ? script.getAttribute("data-msg-" + name) : null;
    if (text === null || text === undefined) return name;
    return text.replace(/\$(\d+)/g, function (match, number) {
      var value = params[Number(number) - 1];
      return value === undefined ? match : String(value);
    });
  }

  // ---- Registry: task type -> editor definition ----
  var editors = {};

  function registerEditor(taskType, definition) {
    editors[taskType] = definition;
  }

  function hasEditor(taskType) {
    return Object.prototype.hasOwnProperty.call(editors, taskType);
  }

  // ---- Small helpers ----
  function el(tag, attrs, text) {
    var node = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (key) {
      node.setAttribute(key, attrs[key]);
    });
    if (text) node.textContent = text;
    return node;
  }

  function languageName(code) {
    try {
      var names = new Intl.DisplayNames([document.documentElement.lang || "en"], { type: "language" });
      return names.of(code) || code;
    } catch (err) {
      return code;
    }
  }

  // ---- Shared form scaffold ----
  function openEditor(task, container, ctx) {
    var editor = editors[task.taskType];
    if (!editor) return false;

    ctx = ctx || {};
    var language = ctx.language || document.documentElement.lang || "en";
    var part = editor.build(task, { language: language });

    container.replaceChildren();

    var form = el("form", { "class": "task-editor", novalidate: "" });
    form.appendChild(el("h3", {}, message(editor.title)));

    form.appendChild(
      el("p", { "class": "task-editor-language" },
        message("language", languageName(language), language))
    );

    editor.guidance.forEach(function (key) {
      form.appendChild(el("p", { "class": "task-editor-guidance" }, message(key)));
    });

    form.appendChild(part.field);

    var error = el("p", { "class": "task-editor-error", role: "alert" });
    error.hidden = true;
    form.appendChild(error);

    var actions = el("div", { "class": "task-editor-actions" });
    var submit = el("button", { type: "submit", "class": "btn-primary" }, message(editor.submit));
    var cancel = el("button", { type: "button" }, message("cancel"));
    actions.appendChild(submit);
    actions.appendChild(cancel);
    form.appendChild(actions);

    cancel.addEventListener("click", function () {
      container.replaceChildren();
      if (ctx.onClose) ctx.onClose();
    });

    form.addEventListener("submit", function (event) {
      event.preventDefault();
      var problem = part.validate();
      if (problem) {
        error.textContent = problem;
        error.hidden = false;
        part.focus();
        return;
      }
      error.hidden = true;
      showDone(container, task, editor);
    });

    container.appendChild(form);
    part.focus();
    return true;
  }

  function showDone(container, task, editor) {
    container.replaceChildren();
    var box = el("div", { "class": "task-editor task-editor-done", role: "status" });
    box.appendChild(el("p", {}, message(editor.done)));
    if (typeof task.wikidataUrl === "string" && task.wikidataUrl.indexOf("https://") === 0) {
      var link = el("a", { href: task.wikidataUrl, target: "_blank", rel: "noopener" },
        message("open-wikidata"));
      box.appendChild(link);
    }
    container.appendChild(box);
  }

  // ---- missing_description editor ----
  // title, guidance, submit and done are message names (data-msg-* suffixes).
  registerEditor("missing_description", {
    title: "description-title",
    guidance: [
      "description-guidance-phrase",
      "description-guidance-case",
      "description-guidance-verify"
    ],
    submit: "description-submit",
    done: "description-done",
    build: function (task, ctx) {
      var id = "description-" + String(task.qid).replace(/[^A-Za-z0-9_-]/g, "");
      var wrapper = el("div", { "class": "task-editor-field" });

      var label = el("label", { "for": id }, message("description-label"));
      var textarea = el("textarea", {
        id: id,
        rows: "2",
        maxlength: String(DESCRIPTION_MAX_LENGTH),
        lang: ctx.language,
        "aria-describedby": id + "-counter"
      });
      var counter = el("p", { id: id + "-counter", "class": "task-editor-counter" },
        message("counter", 0, DESCRIPTION_MAX_LENGTH));

      textarea.addEventListener("input", function () {
        counter.textContent = message("counter", textarea.value.length, DESCRIPTION_MAX_LENGTH);
      });

      wrapper.appendChild(label);
      wrapper.appendChild(textarea);
      wrapper.appendChild(counter);

      return {
        field: wrapper,
        focus: function () { textarea.focus(); },
        validate: function () {
          var value = textarea.value;
          if (value.trim() === "") {
            return message("description-empty");
          }
          if (value.length > DESCRIPTION_MAX_LENGTH) {
            return message("description-too-long", DESCRIPTION_MAX_LENGTH);
          }
          return null;
        }
      };
    }
  });

  window.ScoutTaskEditors = {
    has: hasEditor,
    open: openEditor,
    register: registerEditor,
    message: message,
    DESCRIPTION_MAX_LENGTH: DESCRIPTION_MAX_LENGTH
  };
})();
