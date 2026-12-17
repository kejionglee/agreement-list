import type { ReactNode } from "react";

interface FormSectionProps {
  id: string;
  title: string;
  description?: string;
  children: ReactNode;
}

export function FormSection({ id, title, description, children }: FormSectionProps) {
  return (
    <section id={id} className="form-section" aria-labelledby={`${id}-title`}>
      <header className="form-section-heading">
        <h3 id={`${id}-title`}>{title}</h3>
        {description && <p>{description}</p>}
      </header>
      <div className="form-section-content">{children}</div>
    </section>
  );
}
