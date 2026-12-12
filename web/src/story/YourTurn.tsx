import { Shot } from "../ui";

export function YourTurn() {
  return (
    <section id="your-turn" className="chapter night">
      <div className="chapter-inner your-turn">
        <div>
          <p className="kicker">For the lawyer</p>
          <h2 className="headline">Now take a seat in the jury room.</h2>
          <p className="lede">Stop any deliberation, take a juror's chair, and make your argument to the other eleven.</p>
          <a className="cta" href="#/studio">
            Open the studio
          </a>
        </div>
        <Shot ratio="4 / 5" src="/gen/your-chair.jpg" alt="An empty chair at the jury table" />
      </div>
    </section>
  );
}
