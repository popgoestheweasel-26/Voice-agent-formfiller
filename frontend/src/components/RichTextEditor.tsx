import TextAlign from "@tiptap/extension-text-align";
import { Placeholder } from "@tiptap/extensions";
import { EditorContent, useEditor, type Editor } from "@tiptap/react";
import StarterKit from "@tiptap/starter-kit";
import {
  AlignCenter, AlignLeft, AlignRight, Bold, Italic, Link2, List, ListOrdered, Redo2,
  RemoveFormatting, Strikethrough, Underline, Undo2,
} from "lucide-react";
import { useEffect, type ReactNode } from "react";
import { useFormStore } from "../state/formStore";

/** Notes editor. The store holds the HTML; voice updates bump `notesVersion`, which
 *  reloads the editor through its own API (so its internal document stays consistent). */
export function RichTextEditor() {
  const html = useFormStore((s) => s.values.notesHtml);
  const version = useFormStore((s) => s.notesVersion);
  const setValue = useFormStore((s) => s.setValue);

  const editor = useEditor({
    extensions: [
      StarterKit.configure({ link: { openOnClick: false } }),
      TextAlign.configure({ types: ["heading", "paragraph"] }),
      Placeholder.configure({ placeholder: "Start typing or paste content from Word..." }),
    ],
    content: html,
    immediatelyRender: true,
    onUpdate: ({ editor }) => setValue("notesHtml", editor.isEmpty ? "" : editor.getHTML()),
  });

  useEffect(() => {
    if (editor && editor.getHTML() !== html) editor.commands.setContent(html, { emitUpdate: false });
    // Only external changes (voice / reset) bump the version.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editor, version]);

  return (
    <div className="border border-slate-200">
      {editor && <Toolbar editor={editor} />}
      <div className="max-h-[420px] overflow-auto bg-white px-6 py-5 text-[15px] leading-relaxed text-slate-800">
        <EditorContent editor={editor} />
      </div>
    </div>
  );
}

function Btn({ title, onClick, active, children }: { title: string; onClick: () => void; active?: boolean; children: ReactNode }) {
  return (
    <button
      type="button"
      title={title}
      aria-label={title}
      aria-pressed={active}
      onMouseDown={(e) => e.preventDefault()}
      onClick={onClick}
      className={`grid h-9 w-10 place-items-center rounded border border-slate-200 bg-white text-slate-700 hover:bg-slate-50 ${active ? "bg-slate-200" : ""}`}
    >
      {children}
    </button>
  );
}

function Toolbar({ editor }: { editor: Editor }) {
  const c = () => editor.chain().focus();
  const sep = <span className="mx-1 h-6 w-px bg-slate-300" />;
  return (
    <div className="flex flex-wrap items-center gap-1.5 border-b border-slate-200 bg-slate-100 px-3 py-2.5">
      <Btn title="Undo" onClick={() => c().undo().run()}><Undo2 size={16} /></Btn>
      <Btn title="Redo" onClick={() => c().redo().run()}><Redo2 size={16} /></Btn>
      {sep}
      <Btn title="Bold" active={editor.isActive("bold")} onClick={() => c().toggleBold().run()}><Bold size={16} /></Btn>
      <Btn title="Italic" active={editor.isActive("italic")} onClick={() => c().toggleItalic().run()}><Italic size={16} /></Btn>
      <Btn title="Underline" active={editor.isActive("underline")} onClick={() => c().toggleUnderline().run()}><Underline size={16} /></Btn>
      <Btn title="Strikethrough" active={editor.isActive("strike")} onClick={() => c().toggleStrike().run()}><Strikethrough size={16} /></Btn>
      {sep}
      <Btn title="Bulleted list" active={editor.isActive("bulletList")} onClick={() => c().toggleBulletList().run()}><List size={16} /></Btn>
      <Btn title="Numbered list" active={editor.isActive("orderedList")} onClick={() => c().toggleOrderedList().run()}><ListOrdered size={16} /></Btn>
      {sep}
      <Btn title="Align left" onClick={() => c().setTextAlign("left").run()}><AlignLeft size={16} /></Btn>
      <Btn title="Align center" onClick={() => c().setTextAlign("center").run()}><AlignCenter size={16} /></Btn>
      <Btn title="Align right" onClick={() => c().setTextAlign("right").run()}><AlignRight size={16} /></Btn>
      {sep}
      <Btn
        title="Link"
        active={editor.isActive("link")}
        onClick={() => {
          const url = window.prompt("Link URL", editor.getAttributes("link").href ?? "https://");
          if (url === null) return;
          if (url === "") c().unsetLink().run();
          else c().extendMarkRange("link").setLink({ href: url }).run();
        }}
      >
        <Link2 size={16} />
      </Btn>
      <Btn title="Clear formatting" onClick={() => c().unsetAllMarks().clearNodes().run()}><RemoveFormatting size={16} /></Btn>
    </div>
  );
}
