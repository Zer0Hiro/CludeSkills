// Crop + scale a PNG (used by vpp_edit.py render). Run as: java Crop.java IN OUT X Y W H SCALE
// or: java Crop.java IN   (prints WIDTHxHEIGHT)
import javax.imageio.ImageIO;
import java.awt.Graphics2D;
import java.awt.RenderingHints;
import java.awt.image.BufferedImage;
import java.io.File;

public class Crop {
    public static void main(String[] a) throws Exception {
        BufferedImage im = ImageIO.read(new File(a[0]));
        if (a.length == 1) {
            System.out.println(im.getWidth() + "x" + im.getHeight());
            return;
        }
        int x = Math.max(0, Integer.parseInt(a[2])), y = Math.max(0, Integer.parseInt(a[3]));
        int w = Math.min(Integer.parseInt(a[4]), im.getWidth() - x);
        int h = Math.min(Integer.parseInt(a[5]), im.getHeight() - y);
        double s = Double.parseDouble(a[6]);
        BufferedImage sub = im.getSubimage(x, y, w, h);
        int ow = Math.max(1, (int) (w * s)), oh = Math.max(1, (int) (h * s));
        BufferedImage out = new BufferedImage(ow, oh, BufferedImage.TYPE_INT_RGB);
        Graphics2D g = out.createGraphics();
        g.setRenderingHint(RenderingHints.KEY_INTERPOLATION, RenderingHints.VALUE_INTERPOLATION_BILINEAR);
        g.setRenderingHint(RenderingHints.KEY_RENDERING, RenderingHints.VALUE_RENDER_QUALITY);
        g.drawImage(sub, 0, 0, ow, oh, null);
        g.dispose();
        ImageIO.write(out, "png", new File(a[1]));
        System.out.println(ow + "x" + oh);
    }
}
